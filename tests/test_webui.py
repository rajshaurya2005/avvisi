from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

import run_market_agent
from market_agent.db import (
    init_db,
    mark_email_status,
    record_rate_limit_event,
    record_schedule_failure,
    record_webhook_event,
)
from market_agent.scheduler import mark_schedules_run
from market_agent.webui import DaemonController, create_webui_app


class TestWebUI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "agent.db"
        self._env_patch = patch.dict(
            os.environ,
            {
                "AGENT_DB_PATH": str(self.db_path),
                "OPENROUTER_API_KEY": "sk-secret-openrouter-value",
                "RESEND_API_KEY": "re_secret_resend_value",
                "TYPESAFE_API_KEY": "ts_secret_jev_value",
                "MARKET_AGENT_DRY_RUN": "",
            },
            clear=False,
        )
        self._env_patch.start()
        init_db(self.db_path)
        self.tick_calls: list[tuple[str, dict[str, object]]] = []
        self.prompt_calls: list[tuple[str, str, bool]] = []
        self.fail_next_prompt = False
        self.block_event: threading.Event | None = None

        def fake_tick(uid: str, **kwargs: object) -> bool:
            if self.block_event is not None:
                self.block_event.wait(timeout=2.0)
            self.tick_calls.append((uid, dict(kwargs)))
            return True

        def fake_prompt(uid: str, prompt: str, dry_run: bool) -> str:
            if self.fail_next_prompt:
                self.fail_next_prompt = False
                raise RuntimeError(f"failed with sk-secret-openrouter-value at {self.db_path}")
            self.prompt_calls.append((uid, prompt, dry_run))
            return f"ack:{uid}:{prompt}"

        def fake_cmd(uid: str, cmd: str, _email_id: str, _now: object, *, effective_dry_run: bool) -> bool:
            return cmd in {"PAUSE", "RESUME"} and effective_dry_run in {True, False}

        self.controller = DaemonController(
            default_dry_run=True,
            tick_fn=fake_tick,
            prompt_fn=fake_prompt,
            command_fn=fake_cmd,
        )
        self.app = create_webui_app(self.controller)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8765")
        self.client.__enter__()

    def tearDown(self) -> None:
        if self.block_event is not None:
            self.block_event.set()
        self.client.__exit__(None, None, None)
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_loopback_host_origin_referer_and_security_headers(self) -> None:
        bad_host = self.client.get("/api/overview", headers={"host": "evil.example.com"})
        self.assertEqual(bad_host.status_code, 403)

        testserver_host = self.client.get("/api/overview", headers={"host": "testserver"})
        self.assertEqual(testserver_host.status_code, 403)

        bad_origin = self.client.post(
            "/api/daemon/config",
            json={"dry_run": True},
            headers={"origin": "https://attacker.example"},
        )
        self.assertEqual(bad_origin.status_code, 403)

        cross_port = self.client.post(
            "/api/daemon/config",
            json={"dry_run": True},
            headers={"origin": "http://127.0.0.1:3000"},
        )
        self.assertEqual(cross_port.status_code, 403)

        cross_host_loopback = self.client.post(
            "/api/daemon/config",
            json={"dry_run": True},
            headers={"origin": "http://localhost:8765"},
        )
        self.assertEqual(cross_host_loopback.status_code, 403)

        bad_referer = self.client.post(
            "/api/daemon/config",
            json={"dry_run": True},
            headers={"referer": "http://127.0.0.1:3000/page"},
        )
        self.assertEqual(bad_referer.status_code, 403)

        ok_origin = self.client.post(
            "/api/daemon/config",
            json={"dry_run": False},
            headers={"origin": "http://127.0.0.1:8765"},
        )
        self.assertEqual(ok_origin.status_code, 200)
        self.assertEqual(ok_origin.headers.get("x-frame-options"), "DENY")
        self.assertIn("frame-ancestors 'none'", ok_origin.headers.get("content-security-policy", ""))
        self.assertFalse(ok_origin.json()["daemon"]["config"]["dry_run"])

    def test_static_assets_and_body_validation(self) -> None:
        idx = self.client.get("/")
        self.assertEqual(idx.status_code, 200)
        self.assertIn("avvisi", idx.text)

        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])

        js = self.client.get("/static/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("javascript", js.headers["content-type"])

        bad_json = self.client.post("/api/users", content=b"{invalid", headers={"content-type": "application/json"})
        self.assertEqual(bad_json.status_code, 400)

        oversized = self.client.post(
            "/api/users",
            content=b"a" * 270_000,
            headers={"content-type": "application/json"},
        )
        self.assertEqual(oversized.status_code, 413)

        str_bool = self.client.post("/api/runs/tick", json={"dry_run": "false"})
        self.assertEqual(str_bool.status_code, 400)

    def test_non_slug_user_id_rejected(self) -> None:
        res = self.client.post(
            "/api/users",
            json={"user_id": "!!!", "email": "x@example.com", "timezone": "UTC"},
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.client.get("/api/users/!!!").status_code, 400)
        self.assertEqual(self.client.delete("/api/users/!!!").status_code, 400)

    def test_user_crud_identity_clear_profile_onboarding_and_thread_reset(self) -> None:
        res = self.client.post(
            "/api/users",
            json={
                "user_id": "alice",
                "email": "alice@example.com",
                "reply_to": "alice@mail.example.com",
                "timezone": "America/New_York",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["user"]["reply_to"], "alice@mail.example.com")

        cleared = self.client.post(
            "/api/users",
            json={
                "user_id": "alice",
                "email": "alice2@example.com",
                "reply_to": "",
                "timezone": "UTC",
                "clear_reply_to": True,
            },
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["user"]["email"], "alice2@example.com")
        self.assertEqual(cleared.json()["user"]["reply_to"], "")

        prof = self.client.put(
            "/api/users/alice/profile",
            json={
                "replace_lists": True,
                "updates": {
                    "agent": {"name": "Meridian", "tone": "crisp"},
                    "strategy": {
                        "styles": ["macro"],
                        "risk_tolerance": "moderate",
                        "time_horizon": "5y",
                        "allow_agent_suggestions": False,
                        "notes": "Focus on rates",
                    },
                    "tracking": {
                        "tickers": [{"symbol": "AAPL", "label": "Apple", "category": "tech"}],
                        "crypto_ids": ["bitcoin"],
                        "spot_metals": ["XAU"],
                        "topics": ["Fed policy"],
                        "news_feeds": [{"name": "Feed", "url": "https://example.com/rss.xml"}],
                    },
                    "briefing": {
                        "format_preferences": ["Bullet first"],
                        "include_sections": ["Macro"],
                    },
                    "feedback_rules": ["Keep under 250 words"],
                },
            },
        )
        self.assertEqual(prof.status_code, 200)
        saved = prof.json()["profile"]
        self.assertEqual(saved["agent"]["name"], "Meridian")
        self.assertEqual(saved["tracking"]["spot_metals"], ["XAU"])
        self.assertEqual(saved["feedback_rules"], ["Keep under 250 words"])

        bad_feed = self.client.put(
            "/api/users/alice/profile",
            json={"updates": {"tracking": {"news_feeds": [{"name": "Bad", "url": "http://127.0.0.1/rss"}]}}},
        )
        self.assertEqual(bad_feed.status_code, 400)

        ob_bad = self.client.post("/api/users/alice/onboarding", json={"reset_intro": "false"})
        self.assertEqual(ob_bad.status_code, 400)

        ob = self.client.post("/api/users/alice/onboarding", json={"completed": True, "reset_intro": True})
        self.assertEqual(ob.status_code, 200)
        self.assertTrue(ob.json()["onboarding"]["completed"])
        self.assertIsNone(ob.json()["onboarding"]["intro_sent_at"])

        th = self.client.post("/api/users/alice/thread/reset")
        self.assertEqual(th.status_code, 200)
        self.assertEqual(th.json()["thread"]["references"], [])

        deleted = self.client.delete("/api/users/alice")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/users/alice").status_code, 404)

    def test_schedules_crud_once_preservation_pause_resume_and_backoff(self) -> None:
        self.client.post(
            "/api/users",
            json={"user_id": "bob", "email": "bob@example.com", "timezone": "UTC"},
        )
        created = self.client.post(
            "/api/users/bob/schedules",
            json={
                "schedule_id": "gold-watch",
                "label": "Gold Watcher",
                "kind": "interval",
                "every_minutes": 60,
                "days": ["market_days"],
                "window_start": "09:00",
                "window_end": "17:00",
                "spot_metals": ["XAU"],
                "alert_only": True,
                "alert_thresholds": {"pct_change_1d": 2.5},
            },
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["schedule"], created.json()["schedules"][0])

        record_schedule_failure("bob", "gold-watch", "upstream timeout", db_path=self.db_path)
        edited = self.client.post(
            "/api/users/bob/schedules",
            json={
                "schedule_id": "gold-watch",
                "label": "Gold Watcher v2",
                "kind": "interval",
                "every_minutes": 90,
            },
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["schedule"]["status"], "backed_off")
        self.assertEqual(edited.json()["schedule"]["last_error"], "upstream timeout")
        self.assertEqual(edited.json()["schedule"], edited.json()["schedules"][0])

        toggled_on = self.client.post("/api/users/bob/schedules/gold-watch/toggle", json={"enabled": True})
        self.assertEqual(toggled_on.status_code, 200)
        self.assertEqual(toggled_on.json()["schedules"][0]["failure_count"], 0)

        once_res = self.client.post(
            "/api/users/bob/schedules",
            json={
                "schedule_id": "one-shot",
                "label": "FOMC Note",
                "kind": "once",
                "run_at": "2026-01-01T12:00:00Z",
            },
        )
        self.assertEqual(once_res.status_code, 200)
        mark_schedules_run(["one-shot"], user_id="bob", path=self.db_path)

        re_edit = self.client.post(
            "/api/users/bob/schedules",
            json={
                "schedule_id": "one-shot",
                "label": "FOMC Note Renamed",
                "kind": "once",
                "run_at": "2026-01-01T12:00:00Z",
                "enabled": True,
            },
        )
        self.assertEqual(re_edit.status_code, 200)
        self.assertIsNone(re_edit.json()["schedule"]["next_run_at"])
        self.assertFalse(re_edit.json()["schedule"]["enabled"])

        toggle_completed_once = self.client.post(
            "/api/users/bob/schedules/one-shot/toggle",
            json={"enabled": True},
        )
        self.assertEqual(toggle_completed_once.status_code, 400)

        paused = self.client.post("/api/users/bob/schedules/pause-all")
        self.assertEqual(paused.status_code, 200)
        resumed = self.client.post("/api/users/bob/schedules/resume-all")
        self.assertEqual(resumed.status_code, 200)

        removed = self.client.delete("/api/users/bob/schedules/gold-watch")
        self.assertEqual(removed.status_code, 200)

    def test_daemon_runs_conflict_scrubbing_preview_and_dry_run_lock(self) -> None:
        self.client.post("/api/users", json={"user_id": "carol", "email": "carol@example.com", "timezone": "UTC"})

        started = self.client.post(
            "/api/daemon/start",
            json={"schedule_seconds": 1, "poll_seconds": 0, "workers": 2, "dry_run": True},
        )
        self.assertEqual(started.status_code, 200)
        self.assertTrue(started.json()["daemon"]["running"])

        stopped = self.client.post("/api/daemon/stop")
        self.assertEqual(stopped.status_code, 200)
        self.assertFalse(stopped.json()["daemon"]["running"])

        self.block_event = threading.Event()
        first_tick = self.client.post("/api/runs/tick", json={"user_id": "carol", "dry_run": True})
        self.assertEqual(first_tick.status_code, 202)
        conflict_tick = self.client.post("/api/runs/tick", json={"user_id": "carol", "dry_run": True})
        self.assertEqual(conflict_tick.status_code, 409)
        self.block_event.set()
        self.block_event = None

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            jobs = self.client.get("/api/runs/jobs").json()["jobs"]
            if jobs and jobs[0]["status"] == "completed":
                break
            time.sleep(0.05)

        self.fail_next_prompt = True
        fail_prompt = self.client.post(
            "/api/runs/prompt",
            json={"user_id": "carol", "prompt": "fail me", "dry_run": True},
        )
        self.assertEqual(fail_prompt.status_code, 202)

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            jobs = self.client.get("/api/runs/jobs").json()["jobs"]
            if jobs and jobs[0]["kind"] == "prompt" and jobs[0]["status"] == "failed":
                break
            time.sleep(0.05)

        failed_job = self.client.get("/api/runs/jobs").json()["jobs"][0]
        self.assertEqual(failed_job["status"], "failed")
        self.assertNotIn("sk-secret-openrouter-value", failed_job["error"] or "")

        cmd_res = self.client.post("/api/users/carol/command", json={"command": "PAUSE", "dry_run": True})
        self.assertEqual(cmd_res.status_code, 200)
        self.assertTrue(cmd_res.json()["mutated"])

        outside = Path(self._tmp.name) / "secret.txt"
        outside.write_text("TOP SECRET", encoding="utf-8")
        preview_dir = self.db_path.parent / "previews" / "carol"
        preview_dir.mkdir(parents=True, exist_ok=True)
        link_path = preview_dir / "last-email.html"
        link_path.symlink_to(outside)
        symlink_preview = self.client.get("/api/users/carol/preview")
        self.assertEqual(symlink_preview.status_code, 200)
        self.assertFalse(symlink_preview.json()["exists"])

        link_path.unlink()
        link_path.write_text("<h1>Daily Briefing</h1>", encoding="utf-8")
        preview = self.client.get("/api/users/carol/preview")
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.json()["exists"])
        self.assertIn("<h1>Daily Briefing</h1>", preview.json()["html"])
        self.assertNotIn(str(self.db_path.parent), preview.text)

        locked_ctrl = DaemonController(default_dry_run=True, dry_run_locked=True)
        locked_app = create_webui_app(locked_ctrl)
        with TestClient(locked_app, base_url="http://127.0.0.1:8765") as locked_client:
            deny_cfg = locked_client.post("/api/daemon/config", json={"dry_run": False})
            self.assertEqual(deny_cfg.status_code, 403)
            deny_tick = locked_client.post("/api/runs/tick", json={"dry_run": False})
            self.assertEqual(deny_tick.status_code, 403)
            diag_locked = locked_client.get("/api/diagnostics")
            self.assertTrue(diag_locked.json()["runtime"]["dry_run_locked"])

    def test_security_events_slash_email_id_rate_limits_and_diagnostics(self) -> None:
        self.client.post("/api/users", json={"user_id": "dave", "email": "dave@example.com", "timezone": "UTC"})
        mark_email_status("dave", "em/2026/01", "quarantined", db_path=self.db_path)
        record_webhook_event("svix_123", "email.received", db_path=self.db_path)
        record_rate_limit_event("dave", "inbound_llm", db_path=self.db_path)

        bad_filter = self.client.get("/api/emails?status=invalid")
        self.assertEqual(bad_filter.status_code, 400)

        emails = self.client.get("/api/emails?status=quarantined")
        self.assertEqual(emails.status_code, 200)
        self.assertEqual(len(emails.json()["emails"]), 1)

        marked = self.client.post(
            "/api/emails/status",
            json={"user_id": "dave", "email_id": "em/2026/01", "status": "processed"},
        )
        self.assertEqual(marked.status_code, 200)

        del_email = self.client.delete("/api/emails/dave/em/2026/01")
        self.assertEqual(del_email.status_code, 200)

        hooks = self.client.get("/api/webhooks")
        self.assertEqual(hooks.status_code, 200)
        self.assertEqual(hooks.json()["events"][0]["svix_id"], "svix_123")

        bad_bucket = self.client.post("/api/users/dave/rate-limits/clear", json={"bucket": "unknown"})
        self.assertEqual(bad_bucket.status_code, 400)

        cleared = self.client.post("/api/users/dave/rate-limits/clear", json={"bucket": "inbound_llm"})
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["cleared"], 1)

        diag = self.client.get("/api/diagnostics")
        self.assertEqual(diag.status_code, 200)
        body = diag.text
        self.assertTrue(diag.json()["providers"]["openrouter_api_key"])
        self.assertNotIn("sk-secret-openrouter-value", body)
        self.assertNotIn("re_secret_resend_value", body)
        self.assertNotIn("ts_secret_jev_value", body)
        self.assertNotIn(str(self.db_path), body)

    def test_cli_ui_flags_parse(self) -> None:
        parser = run_market_agent._build_parser()
        args = parser.parse_args(["--ui", "--ui-port", "8899", "--auto-start-daemon", "--dry-run"])
        run_market_agent._validate_args(parser, args)
        self.assertTrue(args.ui)
        self.assertEqual(args.ui_port, 8899)
        self.assertTrue(args.auto_start_daemon)
        self.assertTrue(args.dry_run)


if __name__ == "__main__":
    unittest.main()
