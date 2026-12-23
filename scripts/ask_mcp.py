"""Ask Claude Code one question through the MCP server only, and save the transcript.

    make ask Q="Which Tallgrass delivery points were most constrained yesterday?"

Claude runs in an empty folder without built-in tools, settings files or CLAUDE.md, so
its figures can only come from the server. Every number in the answer is then looked up
in the question and the tool results. Exit code: 0 all found, 1 some were not (listed in
the transcript; a derived or rounded figure also counts), 2 the question was not answered.

Needs the Claude Code CLI signed in: `claude` on PATH, or its path in CLAUDE_BIN.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "part4"
SERVER = "criterion-flow"
NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?")
LIST_RANK = re.compile(r"^\s*(?:\|\s*)?\d+(?:\.\s|\s*\|)", re.MULTILINE)  # "1. " or "| 1 |"


def numbers(text: str) -> dict[float, str]:
    """Every number in `text`, by value, so 26,382 and 26382.0 are the same."""
    # Dates are split into their parts, so "December 21" matches 2026-12-21.
    text = re.sub(r"(\d{4})-(\d{2})-(\d{2})", r"\1 \2 \3", text)
    return {float(m.replace(",", "")): m for m in NUMBER.findall(text)}


def unsupported(answer: str, sources: list[str]) -> list[str]:
    """Numbers in the answer that appear in none of the sources."""
    known = numbers("\n".join(sources))
    found = numbers(LIST_RANK.sub(" ", answer))
    return [text for value, text in found.items() if value not in known]


def server_config() -> str:
    """The server entry of .mcp.json, with absolute paths because Claude runs elsewhere."""
    entry = json.loads((REPO / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"][SERVER]
    args = ["--directory", str(REPO), *entry["args"]]
    return json.dumps({"mcpServers": {SERVER: {**entry, "args": args}}})


def run_claude(question: str, model: str | None) -> list[dict[str, Any]]:
    claude = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if claude is None:
        raise FileNotFoundError("Claude Code CLI not found: put `claude` on PATH or set CLAUDE_BIN")
    command = [
        claude, "--print", "--output-format", "stream-json", "--verbose",
        "--no-session-persistence", "--setting-sources", "",
        "--strict-mcp-config", "--mcp-config", server_config(),
        "--tools", "", "--allowedTools", f"mcp__{SERVER}",
    ]  # fmt: skip
    if model:
        command += ["--model", model]
    with tempfile.TemporaryDirectory() as empty:
        done = subprocess.run(
            command, input=question, capture_output=True, text=True, encoding="utf-8",
            cwd=empty, timeout=300, check=False,
        )  # fmt: skip
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode != 0 or not events:
        raise RuntimeError(f"claude exited with {done.returncode}: {done.stderr[-500:]}")
    return events


def _text(content: str | list[dict[str, Any]]) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text", "") for block in content)


def _pretty(text: str) -> str:
    try:
        return json.dumps(json.loads(text), indent=1, ensure_ascii=False)
    except ValueError:
        return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask a question through the MCP server only.")
    parser.add_argument("question")
    parser.add_argument("--name", help="file name of the transcript (default: from the question)")
    parser.add_argument("--model", help="model alias or id (default: the CLI's own)")
    args = parser.parse_args(argv)
    if not args.question.strip():
        parser.error('give a question, e.g. make ask Q="..."')
    try:
        events = run_claude(args.question, args.model)
    except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"not answered: {exc}", file=sys.stderr)
        return 2

    model, version, answer = "unknown", "", ""
    body: list[str] = []
    results: list[str] = []
    for event in events:
        if event["type"] == "system" and event.get("subtype") == "init":
            model, version = event["model"], event.get("claude_code_version", "")
        elif event["type"] == "assistant":
            for block in event["message"]["content"]:
                if block["type"] == "tool_use":
                    name = block["name"].removeprefix(f"mcp__{SERVER}__")
                    body.append(f"**Tool call:** `{name}({json.dumps(block['input'])})`\n")
                elif block["type"] == "text":
                    body.append(f"**Claude:**\n\n{block['text']}\n")
        elif event["type"] == "user":
            for block in event["message"]["content"]:
                if isinstance(block, dict) and block["type"] == "tool_result":
                    results.append(_text(block["content"]))
                    body.append(
                        "<details><summary>Tool result</summary>\n\n"
                        f"```json\n{_pretty(results[-1])}\n```\n\n</details>\n"
                    )
        elif event["type"] == "result":
            answer = event.get("result", "")

    missing = unsupported(answer, [args.question, *results])
    if not results:
        verdict = "NO TOOL WAS CALLED: nothing in this answer comes from the data."
    elif missing:
        verdict = f"CHECK BY HAND, not in any tool result: {', '.join(missing)}"
    else:
        verdict = "every number in the answer appears in the question or a tool result."
    name = args.name or re.sub(r"[^a-z0-9]+", "-", args.question.lower()).strip("-")[:60]
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.md"
    header = f"# {args.question}\n\nClient: Claude Code {version}. Model: {model}.\n"
    text = "\n".join(
        [header, f"**User:** {args.question}\n", *body, f"**Number check:** {verdict}"]
    )
    path.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{answer}\n\nNumber check: {verdict}\nTranscript: {path.relative_to(REPO)}")
    return 1 if missing or not results else 0


if __name__ == "__main__":
    sys.exit(main())
