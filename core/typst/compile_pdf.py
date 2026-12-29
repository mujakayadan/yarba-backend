"""Compile a single document. Only packaged templates are executable."""

import json
import sys
from pathlib import Path

import typst

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / "templates" / "typst"
    document = sys.stdin.buffer.read().decode()
    template = {"resume": "resume.typ", "cover_letter": "cover_letter.typ"}[
        json.loads(document)["kind"]
    ]
    pdf = typst.compile(
        str(root / template), root=str(root), sys_inputs={"document": document}
    )
    sys.stdout.buffer.write(pdf)
