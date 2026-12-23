"""Snowflake settings come from the environment, and the key never shows up anywhere."""

import base64

import pytest

from criterion_pipeline.config import ConfigError, Settings, SnowflakeSettings
from criterion_pipeline.sync.warehouse import SQL_DIR, Warehouse

KEY = base64.b64encode(b"\x30" + b"k" * 1200).decode()  # shaped like a DER key, but not one
ENV = {
    "SNOWFLAKE_ACCOUNT": "org-acct",
    "SNOWFLAKE_USER": "U",
    "SNOWFLAKE_PRIVATE_KEY": KEY,
    "SNOWFLAKE_ROLE": "R",
    "SNOWFLAKE_WAREHOUSE": "W",
    "SNOWFLAKE_DATABASE": "D",
    "SNOWFLAKE_SCHEMA": "S",
}


def test_settings_are_read_and_the_key_is_hidden() -> None:
    settings = SnowflakeSettings.from_env(ENV)
    assert settings.private_key == b"\x30" + b"k" * 1200
    assert "kkk" not in repr(settings) and KEY[:20] not in repr(settings)


def test_part_1_does_not_need_snowflake() -> None:
    Settings.from_env({"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"})


@pytest.mark.parametrize("name", ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_PRIVATE_KEY"])
def test_missing_variables_are_named(name: str) -> None:
    with pytest.raises(ConfigError, match=name):
        SnowflakeSettings.from_env({**ENV, name: ""})


def test_only_the_account_and_the_key_are_required() -> None:
    """The defaults are the names that the setup script creates."""
    settings = SnowflakeSettings.from_env(
        {"SNOWFLAKE_ACCOUNT": "org-acct", "SNOWFLAKE_PRIVATE_KEY": KEY}
    )
    setup = (SQL_DIR / "00_setup.sql").read_text(encoding="utf-8")
    assert f"CREATE USER IF NOT EXISTS {settings.user}\n" in setup
    assert f"CREATE ROLE IF NOT EXISTS {settings.role};" in setup
    assert f"CREATE WAREHOUSE IF NOT EXISTS {settings.warehouse}\n" in setup
    assert f"CREATE DATABASE IF NOT EXISTS {settings.database};" in setup
    assert settings.schema == "PIPELINE"


@pytest.mark.parametrize("bad", ["<one long line>", "C:/keys/key.pem", KEY[:40], "hunter2hunter2"])
def test_an_unusable_key_is_refused_without_showing_it(bad: str) -> None:
    with pytest.raises(ConfigError, match="not a base64 DER private key") as error:
        SnowflakeSettings.from_env({**ENV, "SNOWFLAKE_PRIVATE_KEY": bad})
    assert bad not in str(error.value)


@pytest.mark.parametrize("bad", ["", "x' OVERWRITE = TRUE --", "20261221T200914Z-4b6e/../other"])
def test_only_a_real_sync_id_reaches_a_stage_path(bad: str) -> None:
    with pytest.raises(ValueError, match="not a sync id"):
        Warehouse(conn=None).copy(bad)
