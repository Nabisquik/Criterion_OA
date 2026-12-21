"""Command line: `python -m criterion_pipeline run` (what `make run` calls)."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import datetime

from criterion_pipeline.config import ConfigError, Settings
from criterion_pipeline.run import EXIT_NOT_STARTED, replay, run


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="criterion_pipeline", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="scrape the sites and load flow_raw")
    run_cmd.add_argument("--pipelines", help="comma-separated subset, e.g. alatenn")
    run_cmd.add_argument(
        "--as-of", help="treat this time as now (ISO with offset), e.g. 2026-12-20T10:00-06:00"
    )
    replay_cmd = commands.add_parser("replay", help="re-load the raw files of an earlier run")
    replay_cmd.add_argument("--run", required=True, dest="run_id", help="run id under data/runs/")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        if args.command == "replay":
            return replay(settings, args.run_id)
        if args.pipelines:
            names = tuple(p.strip() for p in args.pipelines.split(",") if p.strip())
            settings = replace(settings, pipelines=names)
        if args.as_of:
            as_of = datetime.fromisoformat(args.as_of)
            if as_of.tzinfo is None:
                raise ConfigError("--as-of needs a UTC offset, e.g. 2026-12-20T10:00-06:00")
            settings = replace(settings, run_as_of=as_of)
        return run(settings)
    except (ConfigError, ValueError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_NOT_STARTED


if __name__ == "__main__":
    sys.exit(main())
