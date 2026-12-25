"""Runs the workflow canvas's logic tests (canvas.test.js) with Node, so check.sh runs them with every other suite."""
import pathlib
import subprocess
import unittest


class Canvas(unittest.TestCase):
    def test_the_canvas_logic(self):
        r = subprocess.run(["node", "--test", "canvas.test.js"], cwd=pathlib.Path(__file__).resolve().parent, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(?m)^\S* ?pass [1-9]")


if __name__ == "__main__":
    unittest.main()
