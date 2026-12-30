"""Hard size limits: source files 400 lines, Python functions 80, test files 800."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE_LINES, FUNCTION_LINES, TEST_LINES = 400, 80, 800


def problems() -> list[str]:
    found = []
    for top, limit in (("src", FILE_LINES), ("scripts", FILE_LINES), ("tests", TEST_LINES)):
        for path in sorted((ROOT / top).rglob("*")):
            if path.suffix not in (".py", ".js", ".mjs", ".css"):
                continue
            text = path.read_text(encoding="utf-8")
            name = path.relative_to(ROOT)
            if text.count("\n") > limit:
                found.append(f"{name}: {text.count(chr(10))} lines, at most {limit}")
            if path.suffix != ".py" or top == "tests":
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    size = node.end_lineno - node.lineno + 1
                    if size > FUNCTION_LINES:
                        found.append(f"{name}:{node.lineno}: {node.name} has {size} lines")
    return found


if __name__ == "__main__":
    found = problems()
    sys.stderr.write("".join(f"{line}\n" for line in found))
    sys.exit(1 if found else 0)
