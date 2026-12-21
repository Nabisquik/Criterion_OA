"""Settings come from environment variables only, and never leak the password."""

from pathlib import Path

import pytest

from criterion_pipeline.config import ConfigError, Settings

BASE = {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "secret-pw", "POSTGRES_DB": "d"}


def test_defaults() -> None:
    settings = Settings.from_env(BASE)
    assert settings.gas_days == 3
    assert settings.data_dir == Path("data")
    assert settings.pipelines is None
    assert settings.reject_threshold == 0.2
    assert (settings.pg_host, settings.pg_port) == ("127.0.0.1", 5432)


def test_overrides() -> None:
    env = {**BASE, "PIPELINES": "alatenn, tallgrass", "RUN_AS_OF": "2026-12-20T10:00:00-06:00"}
    settings = Settings.from_env(env)
    assert settings.pipelines == ("alatenn", "tallgrass")
    assert settings.run_as_of is not None and settings.run_as_of.utcoffset() is not None


def test_password_is_not_in_repr() -> None:
    assert "secret-pw" not in repr(Settings.from_env(BASE))


def test_missing_variable_is_named() -> None:
    with pytest.raises(ConfigError, match="POSTGRES_PASSWORD"):
        Settings.from_env({"POSTGRES_USER": "u", "POSTGRES_DB": "d"})


@pytest.mark.parametrize(
    "extra",
    [
        {"POSTGRES_PORT": "abc"},
        {"GAS_DAYS": "0"},
        {"REJECT_THRESHOLD": "1.5"},
        {"RUN_AS_OF": "2026-12-20T10:00:00"},  # no UTC offset
    ],
)
def test_invalid_values_are_refused(extra: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({**BASE, **extra})
