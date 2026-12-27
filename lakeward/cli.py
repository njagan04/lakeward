"""`lakeward <platform> [options]`: one command for every Lakeward server.

The MCP Registry runs a PyPI server as `uvx lakeward@<version> <arguments>`, so the platform is
picked by the first argument. `lakeward-adf` stays as the direct command for ADF.
"""

import sys

_SERVERS = {"adf": "Azure Data Factory"}


def main() -> None:
    platform = sys.argv[1] if len(sys.argv) > 1 else ""
    if platform not in _SERVERS:
        listed = "\n".join(f"  {name:<12}{title}" for name, title in _SERVERS.items())
        print(
            f"usage: lakeward <platform> [options]\n\nplatforms:\n{listed}\n\n"
            "Run 'lakeward <platform> --help' for its options.",
            file=sys.stderr,
        )
        sys.exit(0 if platform in ("-h", "--help") else 2)
    sys.argv = [f"lakeward {platform}", *sys.argv[2:]]
    from lakeward_adf import server

    server.main()
