from __future__ import annotations

import contextlib
from pathlib import Path
from typing import AsyncIterator

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from market_agent.db import init_db
from market_agent.webui.controller import DaemonController
from market_agent.webui.http_helpers import (
    SAFE_HTTP_METHODS,
    error_json,
    is_allowed_origin,
    is_local_host,
)
from market_agent.webui.routes_ops import (
    handle_clear_rate_limits,
    handle_daemon_config,
    handle_daemon_start,
    handle_daemon_status,
    handle_daemon_stop,
    handle_delete_email,
    handle_diagnostics,
    handle_get_preview,
    handle_list_emails,
    handle_list_jobs,
    handle_list_webhooks,
    handle_mark_email,
    handle_overview,
    handle_quick_command,
    handle_rate_limits,
    handle_trigger_prompt,
    handle_trigger_tick,
)
from market_agent.webui.routes_schedules import (
    handle_delete_schedule,
    handle_list_schedules,
    handle_pause_all,
    handle_reset_backoff,
    handle_resume_all,
    handle_toggle_schedule,
    handle_upsert_schedule,
)
from market_agent.webui.routes_users import (
    handle_delete_user,
    handle_get_user,
    handle_list_users,
    handle_reset_thread,
    handle_update_onboarding,
    handle_update_profile,
    handle_upsert_user,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_CSP_POLICY = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)


class LoopbackGuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        host = request.headers.get("host", "")
        if not is_local_host(host):
            return error_json("Local Web UI only accepts loopback Host headers.", 403)
        if request.method.upper() not in SAFE_HTTP_METHODS:
            origin = request.headers.get("origin", "")
            referer = request.headers.get("referer", "")
            if not is_allowed_origin(origin, host, referer):
                return error_json("Cross-origin mutating requests are forbidden.", 403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", _CSP_POLICY)
        return response


def _static_text_response(filename: str, media_type: str) -> Response:
    path = (STATIC_DIR / filename).resolve()
    if STATIC_DIR not in path.parents or not path.is_file():
        return error_json("Asset not found.", 404)
    content = path.read_text(encoding="utf-8")
    return Response(content, media_type=media_type, headers={"Cache-Control": "no-store"})


def _serve_index(_request: Request) -> Response:
    path = STATIC_DIR / "index.html"
    if not path.is_file():
        return HTMLResponse("<h1>Web UI assets missing</h1>", status_code=500)
    return HTMLResponse(path.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})


def _serve_styles(_request: Request) -> Response:
    return _static_text_response("styles.css", "text/css; charset=utf-8")


def _serve_script(_request: Request) -> Response:
    return _static_text_response("app.js", "application/javascript; charset=utf-8")


def _build_routes() -> list[Route]:
    return [
        Route("/", _serve_index, methods=["GET"]),
        Route("/static/styles.css", _serve_styles, methods=["GET"]),
        Route("/static/app.js", _serve_script, methods=["GET"]),
        Route("/api/overview", handle_overview, methods=["GET"]),
        Route("/api/diagnostics", handle_diagnostics, methods=["GET"]),
        Route("/api/daemon/status", handle_daemon_status, methods=["GET"]),
        Route("/api/daemon/start", handle_daemon_start, methods=["POST"]),
        Route("/api/daemon/stop", handle_daemon_stop, methods=["POST"]),
        Route("/api/daemon/config", handle_daemon_config, methods=["POST"]),
        Route("/api/runs/tick", handle_trigger_tick, methods=["POST"]),
        Route("/api/runs/prompt", handle_trigger_prompt, methods=["POST"]),
        Route("/api/runs/jobs", handle_list_jobs, methods=["GET"]),
        Route("/api/users", handle_list_users, methods=["GET"]),
        Route("/api/users", handle_upsert_user, methods=["POST"]),
        Route("/api/users/{user_id}", handle_get_user, methods=["GET"]),
        Route("/api/users/{user_id}", handle_delete_user, methods=["DELETE"]),
        Route("/api/users/{user_id}/profile", handle_update_profile, methods=["PUT"]),
        Route("/api/users/{user_id}/onboarding", handle_update_onboarding, methods=["POST"]),
        Route("/api/users/{user_id}/thread/reset", handle_reset_thread, methods=["POST"]),
        Route("/api/users/{user_id}/command", handle_quick_command, methods=["POST"]),
        Route("/api/users/{user_id}/preview", handle_get_preview, methods=["GET"]),
        Route("/api/users/{user_id}/rate-limits", handle_rate_limits, methods=["GET"]),
        Route("/api/users/{user_id}/rate-limits/clear", handle_clear_rate_limits, methods=["POST"]),
        Route("/api/users/{user_id}/schedules", handle_list_schedules, methods=["GET"]),
        Route("/api/users/{user_id}/schedules", handle_upsert_schedule, methods=["POST"]),
        Route("/api/users/{user_id}/schedules/pause-all", handle_pause_all, methods=["POST"]),
        Route("/api/users/{user_id}/schedules/resume-all", handle_resume_all, methods=["POST"]),
        Route("/api/users/{user_id}/schedules/{schedule_id}", handle_delete_schedule, methods=["DELETE"]),
        Route("/api/users/{user_id}/schedules/{schedule_id}/toggle", handle_toggle_schedule, methods=["POST"]),
        Route("/api/users/{user_id}/schedules/{schedule_id}/reset-backoff", handle_reset_backoff, methods=["POST"]),
        Route("/api/emails", handle_list_emails, methods=["GET"]),
        Route("/api/emails/status", handle_mark_email, methods=["POST"]),
        Route("/api/emails/{user_id}/{email_id:path}", handle_delete_email, methods=["DELETE"]),
        Route("/api/webhooks", handle_list_webhooks, methods=["GET"]),
    ]


def create_webui_app(
    controller: DaemonController | None = None,
    *,
    auto_start_daemon: bool = False,
    poll_seconds: int = 10,
    schedule_seconds: int = 2,
    workers: int = 8,
    dry_run: bool = True,
    dry_run_locked: bool = False,
) -> Starlette:
    init_db()
    ctrl = controller or DaemonController(default_dry_run=dry_run, dry_run_locked=dry_run_locked)

    @contextlib.asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
        if auto_start_daemon:
            ctrl.start(
                poll_seconds=poll_seconds,
                schedule_seconds=schedule_seconds,
                workers=workers,
                dry_run=dry_run,
            )
        try:
            yield
        finally:
            ctrl.shutdown()

    app = Starlette(
        routes=_build_routes(),
        middleware=[Middleware(LoopbackGuardMiddleware)],
        lifespan=_lifespan,
    )
    app.state.controller = ctrl
    return app


__all__ = [
    "LoopbackGuardMiddleware",
    "STATIC_DIR",
    "create_webui_app",
]
