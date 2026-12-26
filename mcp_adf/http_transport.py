"""
Streamable HTTP transport, for self-hosting the server for a chatbot or agent.

The server acts as one identity (its own Azure login) for every caller, so every request
must carry the deployment's bearer token. Listens on localhost unless told otherwise, and
then only behind a TLS-terminating proxy. Host and Origin are checked against an allow-list,
so a web page can't reach a local server through the browser (DNS rebinding).
"""

import contextlib
import hmac
import ipaddress
import logging
import os
import secrets
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

logger = logging.getLogger(__name__)

TOKEN_ENV = "ADF_MCP_HTTP_TOKEN"
_MIN_TOKEN_LENGTH = 32


def load_or_create_token(state_dir: Path) -> tuple[str, Path | None]:
    """
    The bearer token: ADF_MCP_HTTP_TOKEN if set, else the one saved in the state folder,
    else a new random one saved there, readable only by the current user. Returns
    (token, path it was created at). Refuses to start on a missing, empty or short token.
    """
    if token := os.environ.get(TOKEN_ENV):
        _check_token(token, TOKEN_ENV)
        return token, None
    path = state_dir / "http-token"
    if path.exists():
        _check_private(path)
        token = path.read_text(encoding="utf-8").strip()
        _check_token(token, str(path))
        return token, None
    state_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    # Create the token inside a fresh private folder, so the file is owner-only from the moment
    # it exists (it inherits the folder's permissions), then move it into place in one step.
    private = state_dir / f".http-token-{secrets.token_hex(4)}"
    private.mkdir(mode=0o700)
    try:
        if not _owner_only(private):
            sys.exit(f"lakeward-adf: couldn't restrict {path} to the current user. Set {TOKEN_ENV} instead.")
        tmp = private / "http-token"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token)
        # Make the file's own permissions explicit too: a moved file that only inherits them
        # would take on the destination folder's instead.
        if not _owner_only(tmp):
            sys.exit(f"lakeward-adf: couldn't restrict {path} to the current user. Set {TOKEN_ENV} instead.")
        os.replace(tmp, path)
    finally:
        for leftover in private.glob("*"):
            leftover.unlink()
        private.rmdir()
    return token, path


def _check_private(path: Path) -> None:
    """A token file others can read, or that someone else put there, protects nothing. POSIX
    only: on Windows the file sits in the user's own profile unless ADF_MCP_HOME moves it."""
    if os.name == "nt":
        return
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        sys.exit(
            f"lakeward-adf: {path} belongs to, or can be opened by, another user. Delete it to get "
            f"a new private token, or set {TOKEN_ENV}."
        )


def _check_token(token: str, source: str) -> None:
    if len(token) < _MIN_TOKEN_LENGTH:
        sys.exit(f"lakeward-adf: the HTTP token from {source} must be at least {_MIN_TOKEN_LENGTH} characters")


def _owner_only(target: Path) -> bool:
    """
    POSIX: the 0o700 / 0o600 modes already did it. Windows: replace the target's inherited
    permissions with full control for the current account only (for a folder, inherited by
    everything created inside it). The account is named by its SID (not the USERNAME variable)
    and the system's own tools are called by absolute path (not through PATH). Returns whether
    that worked.
    """
    if os.name != "nt":
        return True
    import subprocess

    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    who = subprocess.run([str(system32 / "whoami.exe"), "/user", "/fo", "csv", "/nh"], capture_output=True, text=True)
    sid = who.stdout.strip().rsplit(",", 1)[-1].strip('"') if who.returncode == 0 else ""
    if not sid.startswith("S-1-"):
        return False
    grant = f"*{sid}:(OI)(CI)F" if target.is_dir() else f"*{sid}:F"
    result = subprocess.run(
        [str(system32 / "icacls.exe"), str(target), "/inheritance:r", "/grant:r", grant], capture_output=True
    )
    return result.returncode == 0


class BearerAuth:
    """Rejects every HTTP request without `Authorization: Bearer <token>` (constant-time check)."""

    def __init__(self, app, token: str):
        if len(token) < _MIN_TOKEN_LENGTH:
            raise ValueError("HTTP token too short")
        self.app = app
        self._token = token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            header = dict(scope["headers"]).get(b"authorization", b"")
            given = header[7:] if header[:7].lower() == b"bearer " else b""
            if not given or not hmac.compare_digest(given, self._token):
                logger.warning("Refused a request without a valid token from %s", (scope.get("client") or ["?"])[0])
                response = JSONResponse(
                    {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class _Endpoint:
    def __init__(self, manager: StreamableHTTPSessionManager):
        self.manager = manager

    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def security_settings(port: int, extra_hosts: list[str] = ()) -> TransportSecuritySettings:
    """Host headers (and browser Origins) the server answers to: localhost on its port, plus
    the names it is published under, e.g. mcp.example.com behind a proxy."""
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", *extra_hosts]
    origins = [f"{scheme}://{h}" for h in hosts for scheme in ("http", "https")]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def build_app(server: Server, token: str, security: TransportSecuritySettings, **manager_options):
    """ASGI app serving MCP at /mcp behind the bearer token and the Host/Origin checks."""
    manager = StreamableHTTPSessionManager(app=server, security_settings=security, **manager_options)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        async with manager.run():
            yield

    app = Starlette(
        routes=[Route("/mcp", endpoint=_Endpoint(manager), methods=["GET", "POST", "DELETE"])], lifespan=lifespan
    )
    return BearerAuth(app, token)


def check_bind(host: str, behind_tls_proxy: bool) -> None:
    """Plain HTTP never leaves the machine: another address needs a TLS proxy in front."""
    if not is_loopback(host) and not behind_tls_proxy:
        sys.exit(
            f"lakeward-adf: refusing to serve plain HTTP on {host}. Put a TLS-terminating proxy "
            "(nginx, Caddy, Azure App Service, ...) in front and add --behind-tls-proxy, or "
            "keep the default 127.0.0.1."
        )


def serve(
    server: Server,
    state_dir: Path,
    port: int,
    host: str = "127.0.0.1",
    allowed_hosts: list[str] = (),
    behind_tls_proxy: bool = False,
) -> None:
    import uvicorn

    check_bind(host, behind_tls_proxy)
    token, created = load_or_create_token(state_dir)
    if created:
        print(f"lakeward-adf: new HTTP token saved to {created}", file=sys.stderr)
    print(
        f"lakeward-adf: MCP over HTTP at http://{host}:{port}/mcp (send Authorization: Bearer <token>)", file=sys.stderr
    )
    app = build_app(server, token, security_settings(port, list(allowed_hosts)))
    # Behind a proxy, take the client address from X-Forwarded-For (uvicorn trusts it only
    # from the proxy addresses in FORWARDED_ALLOW_IPS, 127.0.0.1 by default).
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=behind_tls_proxy)
