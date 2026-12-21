"""Settings, read only from environment variables. Never from files."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


class ConfigError(Exception):
    """A required setting is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    pg_user: str
    pg_password: str = field(repr=False)  # never shown in logs or tracebacks
    pg_db: str
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    data_dir: Path = Path("data")
    gas_days: int = 3
    run_as_of: datetime | None = None  # overrides "now" for backfills
    request_delay_s: float = 1.5
    http_timeout_s: float = 30.0
    max_retries: int = 3
    reject_threshold: float = 0.2  # a unit with a higher reject share is failed
    pipelines: tuple[str, ...] | None = None  # None = every registered pipeline
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        missing = [
            name
            for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
            if not env.get(name)
        ]
        if missing:
            raise ConfigError(
                f"Missing environment variables {missing}. `make run` exports them from .env."
            )
        try:
            as_of = env.get("RUN_AS_OF")
            run_as_of = datetime.fromisoformat(as_of) if as_of else None
            if run_as_of is not None and run_as_of.tzinfo is None:
                raise ValueError("RUN_AS_OF needs a UTC offset, e.g. 2026-12-20T10:00:00-06:00")
            pipelines = env.get("PIPELINES")
            settings = cls(
                pg_user=env["POSTGRES_USER"],
                pg_password=env["POSTGRES_PASSWORD"],
                pg_db=env["POSTGRES_DB"],
                pg_host=env.get("POSTGRES_HOST", "127.0.0.1"),
                pg_port=int(env.get("POSTGRES_PORT", "5432")),
                data_dir=Path(env.get("DATA_DIR", "data")),
                gas_days=int(env.get("GAS_DAYS", "3")),
                run_as_of=run_as_of,
                request_delay_s=float(env.get("REQUEST_DELAY_S", "1.5")),
                http_timeout_s=float(env.get("HTTP_TIMEOUT_S", "30")),
                max_retries=int(env.get("MAX_RETRIES", "3")),
                reject_threshold=float(env.get("REJECT_THRESHOLD", "0.2")),
                pipelines=(
                    tuple(p.strip() for p in pipelines.split(",") if p.strip())
                    if pipelines
                    else None
                ),
                log_level=env.get("LOG_LEVEL", "INFO").upper(),
            )
        except ValueError as exc:
            raise ConfigError(f"Invalid setting: {exc}") from exc
        if settings.gas_days < 1 or not 0 <= settings.reject_threshold <= 1:
            raise ConfigError("GAS_DAYS must be >= 1 and REJECT_THRESHOLD between 0 and 1")
        return settings
