"""Configuration for FleetWatch.

All settings come from environment variables (see .env.example) with safe
defaults. No secrets are required: the agent talks to a monitoring API that,
in the bundled demo, is a local mock server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

TRUTHY = {"1", "true", "yes", "on"}

DEFAULT_RESTARTABLE_SERVICES = ("redis", "nginx", "worker", "cache", "queue")


def _env_bool(environ: dict, name: str, default: bool = False) -> bool:
    raw = environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in TRUTHY


@dataclass
class Config:
    """Runtime configuration. Construct directly in tests, or via from_env()."""

    api_url: str = "http://127.0.0.1:8765/api/nodes"
    # Optional template for the remediation endpoint, e.g.
    # "http://host/api/nodes/{node_id}/restart-service". When empty, the
    # endpoint is derived from api_url's origin.
    restart_url_template: str = ""
    poll_seconds: float = 5.0
    trace_path: str = "trace.jsonl"
    outbox_path: str = "outbox.jsonl"
    stop_file: str = "STOP"
    max_restarts_per_hour: int = 3
    disk_threshold_pct: float = 90.0
    stale_seconds: int = 600
    restartable_services: frozenset = field(
        default_factory=lambda: frozenset(DEFAULT_RESTARTABLE_SERVICES)
    )
    llm_summary_enabled: bool = False
    request_timeout: float = 5.0

    @classmethod
    def from_env(cls, environ: dict | None = None) -> "Config":
        env = os.environ if environ is None else environ
        cfg = cls()
        cfg.api_url = env.get("FLEETWATCH_API_URL", cfg.api_url)
        cfg.restart_url_template = env.get(
            "FLEETWATCH_RESTART_URL_TEMPLATE", cfg.restart_url_template
        )
        cfg.poll_seconds = float(
            env.get("FLEETWATCH_POLL_SECONDS", cfg.poll_seconds)
        )
        cfg.trace_path = env.get("FLEETWATCH_TRACE", cfg.trace_path)
        cfg.outbox_path = env.get("FLEETWATCH_OUTBOX", cfg.outbox_path)
        cfg.stop_file = env.get("FLEETWATCH_STOP_FILE", cfg.stop_file)
        cfg.max_restarts_per_hour = int(
            env.get(
                "FLEETWATCH_MAX_RESTARTS_PER_HOUR", cfg.max_restarts_per_hour
            )
        )
        cfg.disk_threshold_pct = float(
            env.get("FLEETWATCH_DISK_THRESHOLD_PCT", cfg.disk_threshold_pct)
        )
        cfg.stale_seconds = int(
            env.get("FLEETWATCH_STALE_SECONDS", cfg.stale_seconds)
        )
        services = env.get("FLEETWATCH_RESTARTABLE_SERVICES")
        if services:
            cfg.restartable_services = frozenset(
                s.strip() for s in services.split(",") if s.strip()
            )
        cfg.llm_summary_enabled = _env_bool(
            env, "FLEETWATCH_LLM_SUMMARY", cfg.llm_summary_enabled
        )
        cfg.request_timeout = float(
            env.get("FLEETWATCH_REQUEST_TIMEOUT", cfg.request_timeout)
        )
        return cfg


def kill_switch_active(config: Config, environ: dict | None = None) -> tuple[bool, str | None]:
    """Return (active, source) for the kill switch.

    The kill switch is active when the FLEETWATCH_STOP environment variable
    is truthy OR the configured STOP file exists. It is checked before the
    agent loop starts and again on every iteration (and during sleeps), so
    the loop stops cleanly within seconds.
    """
    env = os.environ if environ is None else environ
    if env.get("FLEETWATCH_STOP", "").strip().lower() in TRUTHY:
        return True, "env:FLEETWATCH_STOP"
    if config.stop_file and os.path.exists(config.stop_file):
        return True, f"file:{config.stop_file}"
    return False, None
