"""The Databricks README's tool reference lists exactly the server's tools, each with its real kind."""

import re
import unittest
from pathlib import Path

from lakeward_databricks import schemas

README = Path(__file__).resolve().parent.parent / "README.md"


class ReadmeToolsTest(unittest.TestCase):
    def test_tool_reference_matches_the_tools(self):
        rows = dict(re.findall(r"^\| `([a-z_]+)` \| (read-only|mutating) \|", README.read_text(encoding="utf-8"), re.M))
        tools = {t.name: "read-only" if t.annotations.readOnlyHint else "mutating" for t in schemas.TOOLS}
        self.assertEqual(rows, tools)


if __name__ == "__main__":
    unittest.main()
