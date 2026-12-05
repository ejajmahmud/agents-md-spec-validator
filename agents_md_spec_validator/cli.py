"""CLI for AGENTS.md Spec Validator."""
import argparse
import json
from typing import List, Optional
from .core import AgentsMdValidator

_DEMO_MANIFEST = """# AGENTS.md

## Project Overview
Pure-Python microservice library targeting Python 3.11+.

## Build & Test Commands
```bash
pytest -q
ruff check .
```

## Code Conventions
- Scope: `src/**/*.py`
- Always use spaces for indentation.
- Always write docstrings for public classes and functions.
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate repository AGENTS.md manifests")
    parser.add_argument("--file", help="Path to AGENTS.md file")
    parser.add_argument("--max-tokens", type=int, default=8000, help="Hard token budget cap")
    parser.add_argument("--warn-tokens", type=int, default=3500, help="Soft token budget warning threshold")
    args = parser.parse_args(argv)

    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            content = fh.read()
    else:
        content = _DEMO_MANIFEST

    validator = AgentsMdValidator(warn_tokens=args.warn_tokens, max_tokens=args.max_tokens)
    report = validator.validate_text(content)
    print(json.dumps({
        "valid": report.valid,
        "estimatedTokens": report.estimated_tokens,
        "lineCount": report.line_count,
        "sections": [s.title for s in report.sections],
        "globsChecked": report.globs_checked,
        "errors": [{"line": e.line_no, "code": e.code, "message": e.message} for e in report.errors],
        "warnings": [{"line": w.line_no, "code": w.code, "message": w.message} for w in report.warnings],
    }, indent=2))
    return 0 if report.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
