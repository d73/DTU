"""Exercise the CI gate with real Ruff diagnostics, including suppressed ones."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from check_complexity import check


def example(score, owner="Example"):
    return (
        f"class {owner}:\n    async def run(self):  # noqa: C901\n"
        + "        if self.ready: pass\n" * (score - 1)
    )


class ComplexityTests(unittest.TestCase):
    def verify(self, source, baseline, expected_failure):
        with (
            tempfile.TemporaryDirectory() as folder,
            redirect_stdout(io.StringIO()) as output,
        ):
            root = Path(folder).resolve()
            (root / "sample.py").write_text(source, encoding="utf-8")
            self.assertEqual(check(root, baseline), expected_failure)
            return output.getvalue()

    def test_new_function_at_boundary(self):
        self.verify(example(15), {}, False)
        self.assertIn("16 exceeds ceiling 15", self.verify(example(16), {}, True))

    def test_existing_ceiling_is_function_specific(self):
        baseline = {"sample.py:Example.run": 17}
        self.verify("\n\n" + example(17), baseline, False)
        self.assertIn("18 exceeds ceiling 17", self.verify(example(18), baseline, True))
        output = self.verify(example(17) + example(16, "Other"), baseline, True)
        self.assertIn("Other.run", output)

    def test_improvements_are_reported(self):
        baseline = {"sample.py:Example.run": 17}
        self.assertIn(
            "Lower sample.py:Example.run from 17 to 16",
            self.verify(example(16), baseline, False),
        )
        self.assertIn(
            "Remove sample.py:Example.run", self.verify(example(15), baseline, False)
        )
        self.assertIn("Remove sample.py:Example.run", self.verify("", baseline, False))


if __name__ == "__main__":
    unittest.main()
