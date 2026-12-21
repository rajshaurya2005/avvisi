from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from market_agent.core.constants import DEFAULT_USER_ID, QUICK_COMMANDS
from market_agent.core.time_utils import utc_now, utc_now_iso
from market_agent.db import init_db, list_users, use_user_context
from market_agent.dispatcher import MultiUserDispatcher, build_agent, run_user_tick, session_id_for_user
from market_agent.dispatcher.commands import _handle_quick_command
from market_agent.dispatcher.config import _AGENT_EXECUTION_ERRORS
from market_agent.jev_guard import evidence_scope, scrub_sensitive_text
from market_agent.research.model_router import select_synth_model
from market_agent.tools import use_dry_run
from market_agent.webui.http_helpers import safe_error_text, validate_user_id_slug
from market_agent.webui.queries import is_dry_run_env_locked

_CONTROLLER_ERRORS = _AGENT_EXECUTION_ERRORS + (sqlite3.Error, ValueError, KeyError, TypeError, OSError)


class DryRunLockedError(PermissionError):
    pass


class RunConflictError(RuntimeError):
    pass


def _default_prompt_runner(uid: str, prompt: str, dry_run: bool) -> str:
    selection = select_synth_model(
        asset_count=1, deep_score=0.5, settings_only=False, multi_question=False, is_tier_2=False
    )
    with use_user_context(uid), evidence_scope(), use_dry_run(dry_run):
        with build_agent(
            session_id=session_id_for_user(uid),
            model_spec=selection.model_spec,
            thinking_level=selection.thinking_level,
            max_output_tokens=selection.max_output_tokens,
        ) as agent:
            return str(agent(prompt))


class DaemonController:
    def __init__(
        self,
        *,
        default_dry_run: bool = True,
        dry_run_locked: bool = False,
        tick_fn: Callable[..., bool] | None = None,
        prompt_fn: Callable[[str, str, bool], str] | None = None,
        command_fn: Callable[..., bool] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._dry_run_locked = bool(dry_run_locked)
        self._default_dry_run = True if self.is_dry_run_locked() else bool(default_dry_run)
        self._tick_fn = tick_fn or run_user_tick
        self._prompt_fn = prompt_fn or _default_prompt_runner
        self._command_fn = command_fn or _handle_quick_command
        self._dispatcher: MultiUserDispatcher | None = None
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._shutting_down = False
        self._started_at: str | None = None
        self._manual_in_flight: set[str] = set()
        self._config: dict[str, Any] = {
            "poll_seconds": 10,
            "schedule_seconds": 2,
            "workers": 8,
            "dry_run": self._default_dry_run,
        }
        self._activity: deque[dict[str, Any]] = deque(maxlen=200)
        self._jobs: deque[dict[str, Any]] = deque(maxlen=60)
        self._job_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webui-job")

    def is_dry_run_locked(self) -> bool:
        return bool(self._dry_run_locked or is_dry_run_env_locked())

    def _resolve_dry_run_flag(self, requested: bool | None) -> bool:
        if self.is_dry_run_locked():
            if requested is False:
                raise DryRunLockedError("Dry-run is locked by --dry-run or MARKET_AGENT_DRY_RUN.")
            return True
        if requested is None:
            with self._lock:
                return self._default_dry_run
        return bool(requested)

    def _log(self, kind: str, message: str, *, user_id: str | None = None, level: str = "info") -> None:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "timestamp": utc_now_iso(),
            "kind": kind,
            "level": level,
            "user_id": user_id,
            "message": safe_error_text(message, max_chars=400),
        }
        with self._lock:
            self._activity.appendleft(entry)

    def recent_activity(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._activity)[: max(1, min(int(limit), 200))]

    def recent_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in list(self._jobs)[: max(1, min(int(limit), 60))]]

    def set_default_dry_run(self, enabled: bool) -> dict[str, Any]:
        resolved = self._resolve_dry_run_flag(bool(enabled))
        with self._lock:
            self._default_dry_run = resolved
            self._config["dry_run"] = resolved
        self._log("config", f"Default dry-run set to {'ON' if resolved else 'OFF'}.")
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            dispatcher, running, started_at = self._dispatcher, self._running, self._started_at
            config, manual = dict(self._config), set(self._manual_in_flight)
        locked = self.is_dry_run_locked()
        if locked:
            config["dry_run"] = True
        in_flight = sorted(manual | set(dispatcher.in_flight_users() if dispatcher is not None else ()))
        return {
            "running": running,
            "started_at": started_at,
            "dry_run_locked": locked,
            "config": config,
            "in_flight_users": in_flight,
            "in_flight_count": len(in_flight),
        }

    def _daemon_worker(self, uid: str, **kwargs: Any) -> bool:
        dry_run = True if self.is_dry_run_locked() else self._default_dry_run
        acted = self._tick_fn(uid, dry_run=dry_run, **kwargs)
        if acted:
            self._log("daemon", f"Completed active tick (dry_run={dry_run}).", user_id=uid)
        return acted

    def _loop(
        self,
        dispatcher: MultiUserDispatcher,
        stop_event: threading.Event,
        schedule_seconds: int,
        poll_seconds: int,
    ) -> None:
        last_poll_at = 0.0
        interval = max(1, schedule_seconds)
        while not stop_event.is_set():
            now_mono = time.monotonic()
            should_poll = poll_seconds > 0 and (now_mono - last_poll_at >= poll_seconds)
            if should_poll:
                last_poll_at = now_mono
            try:
                dispatched = dispatcher.dispatch_due_users(check_inbox_all=should_poll)
                if dispatched:
                    self._log("dispatch", f"Dispatched {len(dispatched)} user(s): {', '.join(dispatched)}.")
            except _CONTROLLER_ERRORS as exc:
                self._log("daemon", f"Loop error: {safe_error_text(exc)}", level="error")
            stop_event.wait(timeout=interval)

    def start(
        self,
        *,
        poll_seconds: int = 10,
        schedule_seconds: int = 2,
        workers: int = 8,
        dry_run: bool | None = None,
    ) -> dict[str, Any]:
        resolved_dry = self._resolve_dry_run_flag(dry_run)
        init_db()
        with self._lifecycle_lock:
            with self._lock:
                if self._shutting_down:
                    raise RunConflictError("Controller is shutting down.")
                if self._running:
                    return self.status()
                clean_poll, clean_sched = max(0, int(poll_seconds)), max(1, int(schedule_seconds))
                clean_workers = max(1, min(int(workers), 32))
                dispatcher = MultiUserDispatcher(max_workers=clean_workers, worker_fn=self._daemon_worker)
                stop_event = threading.Event()
                thread = threading.Thread(
                    target=self._loop,
                    args=(dispatcher, stop_event, clean_sched, clean_poll),
                    name="webui-daemon-loop",
                    daemon=True,
                )
                self._default_dry_run = resolved_dry
                self._dispatcher, self._stop_event, self._thread = dispatcher, stop_event, thread
                self._running, self._started_at = True, utc_now_iso()
                self._config = {
                    "poll_seconds": clean_poll,
                    "schedule_seconds": clean_sched,
                    "workers": clean_workers,
                    "dry_run": resolved_dry,
                }
                thread.start()
        self._log(
            "daemon",
            f"Daemon started (schedule={clean_sched}s, poll={clean_poll}s, workers={clean_workers}, dry_run={resolved_dry}).",
        )
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lifecycle_lock:
            with self._lock:
                was_running = self._running
                stop_event, thread, dispatcher = self._stop_event, self._thread, self._dispatcher
            if not was_running:
                return self.status()
            if stop_event is not None:
                stop_event.set()
            if thread is not None:
                thread.join(timeout=5)
            if dispatcher is not None:
                dispatcher.shutdown(wait=True)
            with self._lock:
                self._running, self._started_at = False, None
                self._stop_event = self._thread = self._dispatcher = None
        self._log("daemon", "Daemon stopped.")
        return self.status()

    def _reserve_users(self, target_uids: list[str]) -> None:
        with self._lock:
            if self._shutting_down:
                raise RunConflictError("Controller is shutting down.")
            daemon_busy = set(self._dispatcher.in_flight_users()) if self._dispatcher is not None else set()
            busy = sorted(set(target_uids) & (self._manual_in_flight | daemon_busy))
            if busy:
                raise RunConflictError(f"Run already in flight for: {', '.join(busy)}.")
            self._manual_in_flight.update(target_uids)

    def _release_users(self, target_uids: list[str]) -> None:
        with self._lock:
            self._manual_in_flight.difference_update(target_uids)

    def _create_job(self, kind: str, user_id: str | None, dry_run: bool, summary: str) -> dict[str, Any]:
        job = {
            "id": uuid.uuid4().hex[:12],
            "kind": kind,
            "user_id": user_id,
            "status": "running",
            "dry_run": dry_run,
            "summary": safe_error_text(summary, max_chars=160),
            "output": "",
            "error": None,
            "started_at": utc_now_iso(),
            "finished_at": None,
        }
        with self._lock:
            self._jobs.appendleft(job)
        return job

    def _finish_job(self, job: dict[str, Any], *, status: str, output: str = "", error: str | None = None) -> None:
        with self._lock:
            job["status"] = status
            job["output"] = scrub_sensitive_text(output)[:8000] if output else ""
            job["error"] = safe_error_text(error) if error else None
            job["finished_at"] = utc_now_iso()

    def _submit_job(self, job: dict[str, Any], reserved_uids: list[str], fn: Callable[..., None], *args: Any) -> dict[str, Any]:
        try:
            self._job_pool.submit(fn, *args)
        except RuntimeError as exc:
            self._release_users(reserved_uids)
            self._finish_job(job, status="failed", error=str(exc))
            raise RunConflictError("Job runner is shutting down.") from exc
        return dict(job)

    def _execute_tick_job(
        self, job: dict[str, Any], target_uids: list[str], run_schedule_id: str | None, dry_run: bool
    ) -> None:
        acted_uids: list[str] = []
        try:
            for uid in target_uids:
                if self._tick_fn(uid, run_schedule_id=run_schedule_id, dry_run=dry_run):
                    acted_uids.append(uid)
            msg = f"Checked {len(target_uids)} user(s); active={acted_uids or 'none'}."
            self._finish_job(job, status="completed", output=msg)
            self._log("tick", msg, user_id=job["user_id"])
        except _CONTROLLER_ERRORS as exc:
            self._finish_job(job, status="failed", error=str(exc))
            self._log("tick", f"Tick failed: {safe_error_text(exc)}", user_id=job["user_id"], level="error")
        finally:
            self._release_users(target_uids)

    def trigger_tick(
        self, *, user_id: str | None = None, run_schedule_id: str | None = None, dry_run: bool = True
    ) -> dict[str, Any]:
        resolved_dry = self._resolve_dry_run_flag(dry_run)
        init_db()
        target_uids = (
            [validate_user_id_slug(user_id)]
            if user_id
            else ([u["user_id"] for u in list_users()] or [DEFAULT_USER_ID])
        )
        clean_sched = (run_schedule_id or "").strip() or None
        self._reserve_users(target_uids)
        label = f"Tick {', '.join(target_uids)}" + (f" ({clean_sched})" if clean_sched else "")
        job = self._create_job("tick", target_uids[0] if user_id else None, resolved_dry, label)
        return self._submit_job(job, target_uids, self._execute_tick_job, job, target_uids, clean_sched, resolved_dry)

    def _execute_prompt_job(self, job: dict[str, Any], uid: str, prompt: str, dry_run: bool) -> None:
        try:
            output = self._prompt_fn(uid, prompt, dry_run)
            self._finish_job(job, status="completed", output=output)
            self._log("prompt", f"Prompt completed (dry_run={dry_run}).", user_id=uid)
        except _CONTROLLER_ERRORS as exc:
            self._finish_job(job, status="failed", error=str(exc))
            self._log("prompt", f"Prompt failed: {safe_error_text(exc)}", user_id=uid, level="error")
        finally:
            self._release_users([uid])

    def trigger_prompt(self, *, user_id: str, prompt: str, dry_run: bool = True) -> dict[str, Any]:
        resolved_dry = self._resolve_dry_run_flag(dry_run)
        uid = validate_user_id_slug(user_id)
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("prompt must be a non-empty string.")
        self._reserve_users([uid])
        job = self._create_job("prompt", uid, resolved_dry, clean_prompt[:100])
        return self._submit_job(job, [uid], self._execute_prompt_job, job, uid, clean_prompt, resolved_dry)

    def run_quick_command(self, *, user_id: str, command: str, dry_run: bool = True) -> dict[str, Any]:
        resolved_dry = self._resolve_dry_run_flag(dry_run)
        uid = validate_user_id_slug(user_id)
        cmd = (command or "").strip().upper()
        if cmd not in QUICK_COMMANDS:
            raise ValueError(f"Unsupported command '{command}'. Expected one of {', '.join(QUICK_COMMANDS)}.")
        mutated = self._command_fn(uid, cmd, "", utc_now(), effective_dry_run=resolved_dry)
        self._log("command", f"Executed {cmd} (dry_run={resolved_dry}).", user_id=uid)
        return {"user_id": uid, "command": cmd, "dry_run": resolved_dry, "mutated": bool(mutated)}

    def shutdown(self) -> None:
        with self._lock:
            self._shutting_down = True
        self.stop()
        self._job_pool.shutdown(wait=True, cancel_futures=True)


__all__ = ["DaemonController", "DryRunLockedError", "RunConflictError"]
