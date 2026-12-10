#!/usr/bin/env python3
"""Export the FastAPI OpenAPI schema to openapi.json or verify it is up to date."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = PROJECT_ROOT / "openapi.json"


def _configure_test_env() -> None:
    """Force safe test-env defaults before importing the FastAPI app."""
    os.environ["ENVIRONMENT"] = "test"
    os.environ["APP_ENV"] = "test"
    os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017")
    os.environ.setdefault("MONGODB_DATABASE", "test_db")
    os.environ.setdefault("JWT_SECRET_KEY", "test_secret_key_for_jwt_signing_32chars")
    os.environ.setdefault("STORAGE_PROVIDER", "local")


def render_openapi_json() -> str:
    """Import the FastAPI app with test defaults and serialize its OpenAPI schema."""
    _configure_test_env()
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

    from api.main import app

    schema = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export or check the committed OpenAPI schema."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if openapi.json does not match app.openapi().",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Target OpenAPI JSON file path (default: repo root openapi.json).",
    )
    args = parser.parse_args(argv)

    rendered = render_openapi_json()
    output_path: Path = args.output

    if args.check:
        if not output_path.exists():
            print(
                f"{output_path} does not exist. Run 'uv run python scripts/export_openapi.py' to generate it.",
                file=sys.stderr,
            )
            return 1
        existing = output_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing != rendered:
            diff_lines = list(
                difflib.unified_diff(
                    existing.splitlines(),
                    rendered.splitlines(),
                    fromfile=str(output_path),
                    tofile="app.openapi()",
                    lineterm="",
                )
            )
            preview = "\n".join(diff_lines[:80])
            if len(diff_lines) > 80:
                preview += f"\n... ({len(diff_lines) - 80} more diff lines)"
            print(
                "openapi.json is out of date. Run 'uv run python scripts/export_openapi.py' to regenerate it.\n"
                f"{preview}",
                file=sys.stderr,
            )
            return 1
        print("openapi.json is up to date.")
        return 0

    with output_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(rendered)
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
