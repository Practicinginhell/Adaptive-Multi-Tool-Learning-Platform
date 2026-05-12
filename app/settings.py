"""Centralized settings for the pilot backend.

All environment-driven knobs land here so the rest of the code can import
plain attributes instead of poking at os.environ. Settings are read once at
import time; tests that need to change them call `refresh_settings()`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    auto_create_tables: bool
    enable_dev_auth: bool
    enable_a2a_apps: bool

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


def _load() -> Settings:
    app_env = os.environ.get("APP_ENV", "development")
    database_url = os.environ.get("DATABASE_URL", "sqlite:///./adaptive_platform.db")
    # In production, tables must be created by an explicit migration step.
    auto_create_default = app_env.lower() != "production"
    return Settings(
        app_env=app_env,
        database_url=database_url,
        auto_create_tables=_bool_env("AUTO_CREATE_TABLES", auto_create_default),
        enable_dev_auth=_bool_env("ENABLE_DEV_AUTH", False),
        enable_a2a_apps=_bool_env("ENABLE_A2A_APPS", False),
    )


settings: Settings = _load()


def refresh_settings() -> Settings:
    """Re-read environment. Tests use this after monkeypatching os.environ."""
    global settings
    settings = _load()
    return settings
