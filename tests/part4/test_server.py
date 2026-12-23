"""The server as a client sees it, through a real MCP client connected in memory."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from mcp import Client

from mcp_server.server import build_server
from scripts.ask_mcp import unsupported
from tests.part2.helpers import DAY1, insert_rows, row

# 14:59 UTC in December is 8:59 Central: the gas day of the 30th has not started yet.
NOW = datetime(2022, 12, 30, 14, 59, tzinfo=UTC)
ARGS = {"pipeline": "alpha", "gas_day": str(DAY1), "direction": "delivery"}
Call = Callable[[str, dict[str, Any]], tuple[bool, str]]


def client_call(connect: Callable[[], Any], tool: str, args: dict[str, Any]) -> tuple[bool, str]:
    async def go() -> tuple[bool, str]:
        async with Client(build_server(connect, now=lambda: NOW)) as client:
            result = await client.call_tool(tool, args)
            return bool(result.is_error), result.content[0].text

    return asyncio.run(go())


@pytest.fixture
def call(db_keyed: psycopg.Connection) -> Call:
    values = {"tsp": "111111111", "tsp_name": "Alpha Gas", "loc": "10", "loc_name": "Point 10"}
    insert_rows(db_keyed, [row(**values, loc_qti="DPQ", cycle_id=1, eff_gas_day=DAY1)])

    @contextmanager
    def connect() -> Iterator[psycopg.Connection]:
        yield db_keyed

    return lambda tool, args: client_call(connect, tool, args)


def test_three_read_only_tools_and_none_accepts_sql() -> None:
    async def go() -> list[Any]:
        async with Client(build_server(lambda: None)) as client:
            return (await client.list_tools()).tools

    tools = asyncio.run(go())
    assert {t.name for t in tools} == {"list_locations", "get_capacity", "most_constrained"}
    for tool in tools:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert not {"sql", "query", "where", "order_by"} & set(tool.input_schema["properties"])


def test_answer_separates_the_clock_from_the_data(call: Call) -> None:
    is_error, text = call("get_capacity", {**ARGS, "location": "10"})
    assert not is_error
    result = json.loads(text)
    assert result["gas_day_now"] == "2022-12-29"
    assert result["latest_gas_day_loaded"] == str(DAY1)


@pytest.mark.parametrize(
    "bad",
    [
        {"gas_day": "yesterday"},
        {"direction": "sideways"},
        {"limit": 0},
        {"limit": 100000},
        {"pipeline": ""},
    ],
)
def test_invalid_arguments_never_reach_the_database(bad: dict[str, Any]) -> None:
    def connect() -> Any:  # noqa: ANN401
        raise AssertionError("the database was used")

    is_error, text = client_call(connect, "most_constrained", {**ARGS, **bad})
    assert is_error
    assert next(iter(bad)) in text


def test_no_data_is_an_error_the_model_can_read(call: Call) -> None:
    is_error, text = call("most_constrained", {**ARGS, "gas_day": "2030-01-01"})
    assert is_error
    assert "No delivery data is loaded for gas day 2030-01-01" in text
    assert str(DAY1) in text


def test_database_errors_do_not_leak_details(caplog: pytest.LogCaptureFixture) -> None:
    def connect() -> Any:  # noqa: ANN401
        raise psycopg.OperationalError("connection to host 10.0.0.5 failed for user admin")

    is_error, text = client_call(connect, "most_constrained", ARGS)
    assert is_error
    assert "No data" in text
    assert "10.0.0.5" not in text and "admin" not in text
    assert "10.0.0.5" in caplog.text  # the operator still sees it


def test_unexpected_errors_do_not_leak_details() -> None:
    def connect() -> Any:  # noqa: ANN401
        raise RuntimeError("internal detail")

    is_error, text = client_call(connect, "most_constrained", ARGS)
    assert is_error
    assert "internal detail" not in text


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("On December 21, 26,382 of 26382.0 was scheduled.", []),
        ("1. Point 60330: 99.5%\n| 2 | Point 020071 |", []),
        ("It rose by 144, to 26,382.", ["144"]),
        ("About 26,400 was scheduled.", ["26,400"]),
    ],
)
def test_number_check_finds_figures_no_tool_returned(answer: str, expected: list[str]) -> None:
    source = '{"gas_day": "2026-12-21", "loc": "020071", "to": "60330", "q": 26382.0, "u": 99.5}'
    assert unsupported(answer, [source]) == expected
