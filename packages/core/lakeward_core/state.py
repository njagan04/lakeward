"""
Which platform this process serves, its settings, and the folder that holds its audit log and
history. One server per process: a server package calls use() once, when it is imported.
"""

import os
import sys
from pathlib import Path

NAME = ""  # "adf": the command lakeward-adf, the settings ADF_MCP_*, the folder ~/.lakeward/adf
DIR: Path = None  # outside the package, so it survives reinstalls; override with <NAME>_MCP_HOME


def use(name: str) -> None:
    global NAME, DIR
    NAME = name
    DIR = Path(os.environ.get(variable("HOME")) or Path.home() / ".lakeward" / name)


def variable(setting: str) -> str:
    """ALLOW_WRITES -> ADF_MCP_ALLOW_WRITES"""
    return f"{NAME.upper()}_MCP_{setting}"


def flag(setting: str) -> bool:
    return os.environ.get(variable(setting), "").lower() in ("1", "true", "yes")


def logs() -> Path:
    return DIR / "_logs"


def snapshots() -> Path:
    return DIR / "_snapshot"


def restrict() -> None:
    """Only the user running the server may open its log and history: a definition can hold
    sensitive values. Folders from earlier versions are restricted too. The state folder itself
    is left alone, because <NAME>_MCP_HOME may name one that is used for other things as well. On
    Windows the modes do nothing; the default place, the user's profile, is private there."""
    for folder in (logs(), snapshots()):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o700)
        except OSError as exc:
            if isinstance(exc, PermissionError) and folder.is_dir():
                # Not ours: its owner could read, or swap, every definition saved there.
                sys.exit(
                    f"lakeward-{NAME}: {folder} belongs to another user. Remove it, or set "
                    f"{variable('HOME')} to a folder of your own."
                )
            # e.g. a read-only disk: nothing can be saved, but reading must still work
            print(f"lakeward-{NAME}: couldn't restrict {folder} to its owner: {exc}", file=sys.stderr)
