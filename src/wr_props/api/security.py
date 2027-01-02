"""The shared password, the session cookie, and the checks every request goes through."""

import hashlib
import hmac
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from argon2 import PasswordHasher, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COOKIE = "wr_props_session"
SESSION_SECONDS = 30 * 24 * 60 * 60
MIN_PASSWORD, MAX_PASSWORD = 8, 200
MAX_BODY = 5 * 1024 * 1024
# Everything else under /api needs a session.
PUBLIC = {"/api/login", "/api/logout", "/api/session"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

FREE_ATTEMPTS = 5
MAX_WAIT = 60.0  # seconds
FORGET_AFTER = 15 * 60.0  # seconds


def hash_password(password: str) -> str:
    """Return the Argon2 hash to store, or raise ``ValueError`` if the password is unusable."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"the password must have {MIN_PASSWORD} to {MAX_PASSWORD} characters")
    return PasswordHasher().hash(password)


class TooManyAttemptsError(Exception):
    """A client must wait ``seconds`` before trying another password."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"wait {seconds:.0f} seconds")
        self.seconds = seconds


class SignIn:
    """Checks passwords and session cookies.

    Cookies are signed with a key made from the password hash. A new password therefore signs
    everyone out, and there is no second secret to keep.
    """

    def __init__(
        self,
        password_hash: str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        try:
            extract_parameters(password_hash)
        except InvalidHashError:
            raise ValueError(
                "the saved password hash is damaged; run `wr-props set-password` again"
            ) from None
        self._hash = password_hash
        self._key = hashlib.sha256(b"wr-props session\0" + password_hash.encode()).digest()
        self._clock = clock
        self._failures: dict[str, tuple[int, float]] = {}  # client -> count, time of the last
        # Held during a check, so parallel guesses cannot outrun the count, and only one hash at
        # a time takes up its 64 MiB.
        self._checking = threading.Lock()

    def check_password(self, password: str, client: str) -> bool:
        """Return whether ``password`` is right. Raises ``TooManyAttemptsError`` if too soon."""
        with self._checking:
            now = self._clock()
            self._failures = {
                c: (n, at) for c, (n, at) in self._failures.items() if now - at < FORGET_AFTER
            }
            count, last = self._failures.get(client, (0, now))
            if count >= FREE_ATTEMPTS:
                wait = min(2.0 ** min(count - FREE_ATTEMPTS, 10), MAX_WAIT) - (now - last)
                if wait > 0:
                    raise TooManyAttemptsError(wait)
            try:
                PasswordHasher().verify(self._hash, password)
            except VerificationError:
                self._failures[client] = (count + 1, now)
                return False
            self._failures.pop(client, None)
            return True

    def new_session(self) -> str:
        """Return a cookie value that is valid for ``SESSION_SECONDS``."""
        expires = str(int(self._clock()) + SESSION_SECONDS)
        return f"{expires}.{self._sign(expires)}"

    def is_signed_in(self, request: Request) -> bool:
        """Return whether ``request`` carries a valid session cookie."""
        expires, _, signature = request.cookies.get(COOKIE, "").partition(".")
        # Bytes, because comparing text fails on characters outside ASCII.
        if not hmac.compare_digest(signature.encode(), self._sign(expires).encode()):
            return False
        return int(expires) > self._clock()

    def _sign(self, text: str) -> str:
        return hmac.new(self._key, text.encode(), hashlib.sha256).hexdigest()


class Guard:
    """Refuses a request before any route sees it, so a new route cannot forget to.

    Under ``/api`` it requires a session, and for changes also that the app's own pages sent
    the request. Bodies over ``MAX_BODY`` are refused everywhere.
    """

    def __init__(self, app: ASGIApp, sign_in: SignIn) -> None:
        self._app = app
        self._sign_in = sign_in

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope)
        # Not request.url, which a client can distort through the Host header.
        path: str = scope["path"]
        if path == "/api" or path.startswith("/api/"):
            if request.method not in SAFE_METHODS and not _same_origin(request):
                await _refuse(403, "This request did not come from the app.")(scope, receive, send)
                return
            if path not in PUBLIC and not self._sign_in.is_signed_in(request):
                await _refuse(401, "Sign in first.")(scope, receive, send)
                return
        await self._app(scope, _limited(receive), send)


def _same_origin(request: Request) -> bool:
    """Compare the page's address with the one requested. Browsers always send both."""
    origin = urlsplit(request.headers.get("origin", "")).netloc
    return bool(origin) and origin == request.headers.get("host")


def _refuse(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status)


def _limited(receive: Receive) -> Receive:
    """Count the body as it arrives, because its announced length may be missing or wrong."""
    total = 0

    async def limited() -> Message:
        nonlocal total
        message = await receive()
        total += len(message.get("body", b""))
        if total > MAX_BODY:
            raise HTTPException(413, f"The limit is {MAX_BODY // 1024**2} MB.")
        return message

    return limited
