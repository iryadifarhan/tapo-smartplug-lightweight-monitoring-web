"""Optional HTTP Basic authentication for the dashboard and its API."""

from base64 import b64decode
from dataclasses import dataclass
from secrets import compare_digest

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket

CHALLENGE = 'Basic realm="Smart Plug Monitor", charset="UTF-8"'


@dataclass(frozen=True, slots=True, repr=False)
class WebCredentials:
    username: bytes
    password: bytes

    def matches(self, header: str) -> bool:
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "basic" or not token:
            return False
        try:
            username, separator, password = b64decode(token, validate=True).partition(
                b":"
            )
        except ValueError:
            return False
        if not separator:
            return False
        username_matches = compare_digest(username, self.username)
        password_matches = compare_digest(password, self.password)
        return username_matches and password_matches


class BasicAuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"} or scope["path"] == "/api/health":
            await self.app(scope, receive, send)
            return

        connection = HTTPConnection(scope)
        credentials: WebCredentials | None = connection.app.state.web_credentials
        if credentials is None:
            await self.app(scope, receive, send)
            return

        if not credentials.matches(connection.headers.get("authorization", "")):
            if scope["type"] == "websocket":
                await WebSocket(scope, receive, send).close(code=1008)
            else:
                response = JSONResponse(
                    {"detail": "Authentication required"},
                    status_code=401,
                    headers={
                        "WWW-Authenticate": CHALLENGE,
                        "Cache-Control": "no-store",
                    },
                )
                await response(scope, receive, send)
            return

        origin = connection.headers.get("origin")
        if scope["type"] == "http" and scope["method"] == "POST" and origin:
            if origin != f"{connection.url.scheme}://{connection.url.netloc}":
                response = JSONResponse(
                    {"detail": "Origin not allowed"}, status_code=403
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
