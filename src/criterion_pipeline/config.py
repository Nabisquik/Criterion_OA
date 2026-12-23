"""Settings, read only from environment variables. Never from files."""

from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import ClassVar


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
    sync_max_lag_minutes: int = 60  # reconcile fails when a change waited longer (D-024)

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
                sync_max_lag_minutes=int(env.get("SYNC_MAX_LAG_MINUTES", "60")),
            )
        except ValueError as exc:
            raise ConfigError(f"Invalid setting: {exc}") from exc
        if settings.gas_days < 1 or not 0 <= settings.reject_threshold <= 1:
            raise ConfigError("GAS_DAYS must be >= 1 and REJECT_THRESHOLD between 0 and 1")
        return settings


@dataclass(frozen=True)
class SnowflakeSettings:
    """Part 3 only, so Part 1 runs without any of these variables (D-025)."""

    account: str
    user: str
    private_key: bytes = field(repr=False)  # PKCS#8, DER
    role: str
    warehouse: str
    database: str
    schema: str

    # Names created by sql/part3/00_setup.sql. Not secret; override if yours differ.
    DEFAULTS: ClassVar[Mapping[str, str]] = {
        "USER": "CRITERION_SYNC_SVC",
        "ROLE": "CRITERION_SYNC",
        "WAREHOUSE": "CRITERION_WH",
        "DATABASE": "CRITERION",
        "SCHEMA": "PIPELINE",
    }

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SnowflakeSettings:
        env = os.environ if env is None else env
        names = ("ACCOUNT", "PRIVATE_KEY", *cls.DEFAULTS)
        values = {
            name.lower(): env.get(f"SNOWFLAKE_{name}", "").strip() or cls.DEFAULTS.get(name, "")
            for name in names
        }
        missing = [f"SNOWFLAKE_{name}" for name in names if not values[name.lower()]]
        if missing:
            raise ConfigError(f"Missing environment variables {missing}. See .env.example.")
        text = values.pop("private_key")
        try:
            key = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            key = b""
        if len(key) < 256 or key[0] != 0x30:  # a DER key is a SEQUENCE; the value is never shown
            raise ConfigError(
                f"SNOWFLAKE_PRIVATE_KEY is not a base64 DER private key (it has {len(text)} "
                "characters, about 1600 are expected). See the README, Snowflake setup."
            )
        return cls(private_key=key, **values)
