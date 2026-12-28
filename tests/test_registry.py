"""All packages share one version, and server.json (the MCP Registry entry) stays in step with it."""

import json
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {
    p.parent.name: tomllib.loads(p.read_text(encoding="utf-8"))["project"]
    for p in ROOT.glob("packages/*/pyproject.toml")
}


class VersionsTest(unittest.TestCase):
    def test_every_package_and_every_pin_has_the_same_version(self):
        version = PACKAGES["core"]["version"]
        for folder, package in PACKAGES.items():
            self.assertEqual((package["name"], package["version"]), (f"lakeward-{folder}", version))
            for dependency in package["dependencies"]:
                if dependency.startswith("lakeward"):
                    self.assertTrue(dependency.endswith(f"=={version}"), dependency)


class RegistryEntryTest(unittest.TestCase):
    def setUp(self):
        self.entry = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
        self.project = PACKAGES["adf"]

    def test_points_at_this_package_and_version(self):
        package = self.entry["packages"][0]
        self.assertEqual((package["registryType"], package["identifier"]), ("pypi", self.project["name"]))
        self.assertEqual(self.entry["version"], self.project["version"])
        self.assertEqual(package["version"], self.project["version"])
        self.assertLessEqual(len(self.entry["description"]), 100)

    def test_starts_read_only(self):
        # Clients add every argument they find, so a flag here would apply to every install.
        self.assertNotIn("packageArguments", self.entry["packages"][0])

    def test_readme_proves_ownership(self):
        # The registry looks for this exact marker in the published version's PyPI description.
        readme = (ROOT / "packages" / "adf" / self.project["readme"]).read_text(encoding="utf-8")
        self.assertRegex(readme, rf"mcp-name: {re.escape(self.entry['name'])}(\s|-->)")


if __name__ == "__main__":
    unittest.main()
