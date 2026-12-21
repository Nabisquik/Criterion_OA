"""Capture real responses from both sites into tests/fixtures/.

Don't really run this- it has already been ran and static data has been loaded for testing.
Would need to be rerun if there is changes to site, table, etc.

Captured per site, for the last complete gas day (yesterday's):
  * the Timely cycle, receipt and delivery   (normal case)
  * a cycle that is not posted yet           (what "not posted" looks like)
  * the body the layout check reads          (cycle table / page HTML)
Plus the Incapsula challenge page Tallgrass serves to a plain HTTP client.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

from criterion_pipeline.adapters.alatenn import AlaTennAdapter
from criterion_pipeline.adapters.tallgrass import PAGE_URL, TallgrassAdapter
from criterion_pipeline.config import Settings
from criterion_pipeline.fetch import USER_AGENT
from criterion_pipeline.gasday import current_gas_day
from criterion_pipeline.model import Cycle, Direction, FetchRequest

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
log = logging.getLogger("capture_fixtures")


def save(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    log.info("wrote %s (%d bytes)", path.relative_to(FIXTURES.parent.parent), len(body))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # No database is used here; the adapters only need the network settings.
    settings = Settings(pg_user="unused", pg_password="unused", pg_db="unused")
    now = datetime.now(UTC)
    gas_day = current_gas_day(now) - timedelta(days=1)
    # A gas day that already has postings but whose ID3 is not out yet. Tallgrass
    # only answers with an empty file in that case: for a gas day with no postings
    # at all it re-sends the previous download (see D-019), which is no use here.
    not_posted_days = [gas_day + timedelta(days=2), gas_day + timedelta(days=1)]
    not_posted_used: dict[str, str] = {}

    for adapter_cls in (AlaTennAdapter, TallgrassAdapter):
        key, ext = adapter_cls.spec.key, adapter_cls.spec.raw_ext
        with adapter_cls(settings) as adapter:
            assert adapter.contract_body is not None
            save(
                FIXTURES / key / f"contract.{'json' if ext == 'json' else 'html'}",
                adapter.contract_body,
            )
            for direction in Direction:
                raw = adapter.fetch(FetchRequest(key, gas_day, Cycle.TIM, direction))
                save(FIXTURES / key / f"timely_{direction.label}.{ext}", raw.body)
            for day in not_posted_days:
                raw = adapter.fetch(FetchRequest(key, day, Cycle.ID3, Direction.RECEIPT))
                if not adapter.parse(raw.body):
                    save(FIXTURES / key / f"not_posted.{ext}", raw.body)
                    not_posted_used[key] = day.isoformat()
                    break
            else:
                raise SystemExit(f"{key}: found no unposted ID3 cycle; try again later")

    blocked = requests.get(PAGE_URL, headers={"User-Agent": USER_AGENT}, timeout=30)
    save(FIXTURES / "tallgrass" / "blocked.html", blocked.content)

    save(
        FIXTURES / "capture.json",
        json.dumps(
            {
                "captured_at": now.isoformat(),
                "gas_day": gas_day.isoformat(),
                "not_posted_gas_day": not_posted_used,
                "cycle": "TIM",
            },
            indent=2,
        ).encode()
        + b"\n",
    )


if __name__ == "__main__":
    main()
