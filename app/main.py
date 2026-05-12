"""FastAPI application wiring + A2A expose.

This module is intentionally thin. It creates the FastAPI app, registers
routers from ``app.routes.*``, mounts static files, and exposes lazy
agent singletons that the route modules import at call time.

Run locally:
  uvicorn app.main:app                  --port 8000   # FastAPI front
  uvicorn app.main:tutor_a2a_app        --port 8001   # Tutor over A2A
  uvicorn app.main:educator_a2a_app     --port 8002   # Educator over A2A
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.auth import maybe_seed_dev_tokens
from app.db import create_tables
from app.settings import settings

# ----- Lazy agent construction ------------------------------------------------
# Built on first use so unit tests can patch them before any call.

_tutor_agent: Any = None
_educator_agent: Any = None


def get_tutor_agent() -> Any:
    global _tutor_agent
    if _tutor_agent is None:
        from app.agents import build_tutor_agent
        _tutor_agent = build_tutor_agent()
    return _tutor_agent


def get_educator_agent() -> Any:
    global _educator_agent
    if _educator_agent is None:
        from app.agents import build_educator_agent
        _educator_agent = build_educator_agent()
    return _educator_agent


# ----- A2A-exposed apps ------------------------------------------------------
# Disabled by default because the FastAPI boundary owns auth/policy/audit.
# Set ENABLE_A2A_APPS=1 for local experiments.

if settings.enable_a2a_apps:
    try:
        from google.adk.a2a.utils.agent_to_a2a import to_a2a

        tutor_a2a_app = to_a2a(get_tutor_agent(), port=8001)
        educator_a2a_app = to_a2a(get_educator_agent(), port=8002)
    except ImportError as exc:
        raise RuntimeError(
            "ENABLE_A2A_APPS=1 requires google-adk A2A dependencies"
        ) from exc
else:
    tutor_a2a_app = None
    educator_a2a_app = None


# ----- FastAPI app & router registration --------------------------------------

app = FastAPI(title="Adaptive Multi-Tool Learning Platform")

# Register all route modules.
from app.routes.practice import router as practice_router
from app.routes.tutor import router as tutor_router
from app.routes.educator import router as educator_router
from app.routes.teacher import router as teacher_router
from app.routes.lms import router as lms_router
from app.routes.health import router as health_router

app.include_router(practice_router)
app.include_router(tutor_router)
app.include_router(educator_router)
app.include_router(teacher_router)
app.include_router(lms_router)
app.include_router(health_router)


# ----- Startup hooks ----------------------------------------------------------

if settings.auto_create_tables:
    create_tables()

if settings.enable_dev_auth:
    maybe_seed_dev_tokens()


# ----- Test console (static HTML) ---------------------------------------------
# Mounted at /ui/ so it never shadows the typed API routes. A trivial redirect
# from / makes the console the default landing page during local testing.

_STATIC_DIR = Path(__file__).resolve().parent / "static"
if _STATIC_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=_STATIC_DIR, html=True), name="ui")


@app.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/ui/")
