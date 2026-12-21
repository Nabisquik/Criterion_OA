# Test fixtures

Real responses, captured once from the live sites by `scripts/capture_fixtures.py`
(`make fixtures`). Nothing here was edited by hand. `capture.json` records when
they were captured and for which gas day.

| File | What it is |
|---|---|
| `alatenn/timely_receipt.json` | `GetOpAvailPostings` response, gas day 2026-12-19, Timely, receipt (8 rows) |
| `alatenn/timely_delivery.json` | Same, delivery (62 rows). Contains real over-scheduled rows, e.g. LocId 020071 |
| `alatenn/not_posted.json` | Response for a cycle that is not posted (`"Total":0`) |
| `alatenn/contract.json` | The site's cycle code table, read by the layout check |
| `tallgrass/timely_receipt.tsv` | Download (`PointCapacity.txt`), gas day 2026-12-19, Timely, receipt (73 rows) |
| `tallgrass/timely_delivery.tsv` | Same, delivery (246 rows) |
| `tallgrass/not_posted.tsv` | Download for a cycle that is not posted (header only) |
| `tallgrass/contract.html` | The Point Capacity page after the bot challenge, read by the layout check |
| `tallgrass/blocked.html` | The Incapsula challenge page a plain HTTP client gets |

## How the tests use them

- Expected values in the tests were read from these files by eye (see the
  docstring of each test module), never copied from the parser's output.
- Edge cases (negative capacity, renamed column, unknown cycle code, duplicate
  key, truncated response ...) are made inside the test by changing one thing in
  a real response, so each test shows exactly what was broken.
- Tests never touch the network.

## Re-capturing

`make fixtures` overwrites these files with responses for yesterday's gas day.
The literal expected values in `tests/part1/` (row counts, the spot-checked rows,
`FIXTURE_DAY` in `helpers.py`) must then be re-read from the new files.
