"""Playwright re-evaluates non-function waits with eval on later polls."""
import ast
import re
import unittest
from pathlib import Path

FUNCTION = re.compile(r"^\s*(?:async\s+)?(?:function\b|(?:\([^)]*\)|[\w$]+)\s*=>)")


class BrowserWaitTests(unittest.TestCase):
    def test_waits_use_function_predicates(self):
        root = Path(__file__).parent / "browser"
        violations = []
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text("utf8"), filename=str(path))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call):
                    continue
                name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
                if name not in {"wait_for_function", "expect_function"}:
                    continue
                expr = call.args[0] if call.args else next(
                    (kw.value for kw in call.keywords if kw.arg == "expression"), None,
                )
                if not isinstance(expr, ast.Constant) or not isinstance(expr.value, str) or not FUNCTION.match(expr.value):
                    violations.append(f"{path.relative_to(root)}:{call.lineno}")
        self.assertFalse(violations, f"Use explicit JS function predicates ({len(violations)}): {violations}")
