"""All packages share one version, and each server.json (a server's MCP Registry entry) stays in step with it."""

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


ENTRIES = {"adf": ROOT / "server.json", "databricks": ROOT / "packages" / "databricks" / "server.json"}


class RegistryEntryTest(unittest.TestCase):
    def entries(self):
        for folder, path in ENTRIES.items():
            with self.subTest(folder):
                yield folder, PACKAGES[folder], json.loads(path.read_text(encoding="utf-8"))

    def test_points_at_this_package_and_version(self):
        for _, project, entry in self.entries():
            package = entry["packages"][0]
            self.assertEqual((package["registryType"], package["identifier"]), ("pypi", project["name"]))
            self.assertEqual(entry["version"], project["version"])
            self.assertEqual(package["version"], project["version"])
            self.assertLessEqual(len(entry["description"]), 100)

    def test_starts_read_only(self):
        # Clients add every argument they find, so a flag here would apply to every install.
        for _, _, entry in self.entries():
            self.assertNotIn("packageArguments", entry["packages"][0])

    def test_readme_proves_ownership(self):
        # The registry looks for this exact marker in the published version's PyPI description.
        for folder, project, entry in self.entries():
            readme = (ROOT / "packages" / folder / project["readme"]).read_text(encoding="utf-8")
            self.assertRegex(readme, rf"mcp-name: {re.escape(entry['name'])}(\s|-->)")

    def test_plugin_file_starts_every_server_read_only(self):
        # mcp.json is what plugin directories such as cursor.directory install from.
        servers = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        names = [project["name"] for _, project, _ in self.entries()]
        self.assertEqual(servers, {name: {"command": "uvx", "args": [name]} for name in names})


if __name__ == "__main__":
    unittest.main()
