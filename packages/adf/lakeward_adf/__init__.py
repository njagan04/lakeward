import warnings

from lakeward_core import state

state.use("adf")

# azure-mgmt-datafactory ships docstrings with "\d" escapes, which Python 3.12+ reports as a
# SyntaxWarning the first time the SDK is compiled. Harmless, but it fills the MCP client's
# server log on first start. Set here, before any Azure import.
warnings.filterwarnings("ignore", message=r"invalid escape sequence", category=SyntaxWarning)
