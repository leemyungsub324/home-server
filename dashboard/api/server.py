"""읽기 전용 대시보드 API.

이 프로그램은 KIS 키·토큰·텔레그램 토큰을 갖지 않는다. kis-trader 와 homebot 이 남긴 JSON 파일을
읽어서, 로그인한 사람에게 돌려줄 뿐이다. 주문 기능은 없다.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import struct
import time

from aiohttp import web

log = logging.getLogger("dashboard")

SESSION_SEC = 12 * 3600
MAX_FAILS, FAIL_WINDOW, LOCK_SEC = 5, 900, 900
MAX_SESSIONS = 20
# 화면 파일. 컨테이너에서는 server.py 옆의 web/, 저장소에서는 ../web
_HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = next((d for d in (os.path.join(_HERE, "web"), os.path.join(_HERE, "..", "web")) if os.path.isdir(d)), "web")
PAGES = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}


def hash_password(password: str, salt: bytes) -> str:
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt:{salt.hex()}:{h.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split(":")[1])
    return hmac.compare_digest(hash_password(password, salt), stored)


def totp(secret_b32: str, counter: int) -> str:
    """RFC 6238 (SHA-1, 6자리, 30초). counter = unix 시각 // 30"""
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    d = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = d[-1] & 0x0F
    return f"{(struct.unpack('>I', d[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


class Auth:
    def __init__(self, password_hash: str, totp_secret: str, state_dir: str, clock=time.time):
        self.password_hash, self.totp_secret, self.clock = password_hash, totp_secret, clock
        self.alert_path = os.path.join(state_dir, "alerts.json")
        self.fails: list[float] = []
        self.locked_until = 0.0
        self.last_counter = 0                       # 한 번 쓴 OTP 는 다시 못 쓴다
        self.sessions: dict[str, float] = {}        # sha256(토큰) → 만료 시각

    def locked(self) -> bool:
        return self.clock() < self.locked_until

    def login(self, password: str, code: str) -> str | None:
        now = self.clock()
        ok_pw = check_password(password, self.password_hash)
        current = int(now // 30)
        used = None
        for c in (current - 1, current, current + 1):
            if c > self.last_counter and hmac.compare_digest(totp(self.totp_secret, c).encode(), code.encode()):
                used = c
        if not (ok_pw and used):
            self._fail(now)
            return None
        self.last_counter = used
        self.fails.clear()
        self.sessions = {k: v for k, v in self.sessions.items() if v > now}
        while len(self.sessions) >= MAX_SESSIONS:
            del self.sessions[min(self.sessions, key=self.sessions.get)]
        token = secrets.token_urlsafe(32)
        self.sessions[self._key(token)] = now + SESSION_SEC
        return token

    def _fail(self, now: float) -> None:
        self.fails = [t for t in self.fails if now - t < FAIL_WINDOW] + [now]
        if len(self.fails) >= MAX_FAILS:
            self.locked_until = now + LOCK_SEC
            self.fails.clear()
            log.warning("로그인 %d회 실패 → %d분 잠금", MAX_FAILS, LOCK_SEC // 60)
            try:
                with open(self.alert_path, "w") as f:
                    json.dump({"locked_at": now}, f)
            except OSError:
                log.warning("잠금 알림 파일 기록 실패")

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def valid(self, token: str) -> bool:
        return self.sessions.get(self._key(token), 0) > self.clock()

    def logout(self, token: str) -> None:
        self.sessions.pop(self._key(token), None)


def read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def create_app(auth: Auth, origin: str, server_file: str, trading_file: str) -> web.Application:
    login_lock = asyncio.Lock()

    @web.middleware
    async def headers(request, handler):
        try:
            resp = web.Response(status=204) if request.method == "OPTIONS" else await handler(request)
        except web.HTTPException as e:
            resp = web.json_response({"error": e.reason}, status=e.status)
        resp.headers.update({
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Allow-Methods": "GET, POST",
            "Access-Control-Allow-Private-Network": "true",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Strict-Transport-Security": "max-age=31536000",
        })
        return resp

    def bearer(request) -> str:
        h = request.headers.get("Authorization", "")
        token = h[7:] if h.startswith("Bearer ") else ""
        if not token or not auth.valid(token):
            raise web.HTTPUnauthorized()
        return token

    async def login(request):
        # 동시 요청으로 잠금을 우회하지 못하게 한 번에 하나만 처리한다
        if auth.locked() or login_lock.locked():
            raise web.HTTPTooManyRequests()
        async with login_lock:
            try:
                body = await asyncio.wait_for(request.json(), 5)
                password, code = str(body["password"]), str(body["code"])
            except (ValueError, KeyError, TypeError, asyncio.TimeoutError):
                raise web.HTTPBadRequest() from None
            token = await asyncio.to_thread(auth.login, password, code)
            if token is None:
                await asyncio.sleep(1)
                raise web.HTTPUnauthorized()
        return web.json_response({"token": token, "expires_in": SESSION_SEC})

    async def data(request):
        bearer(request)
        printer_file = os.path.join(os.path.dirname(server_file), "printer.json")
        return web.json_response({"now": time.time(), "server": read_json(server_file),
                                  "printer": read_json(printer_file), "trading": read_json(trading_file)})

    async def logout(request):
        auth.logout(bearer(request))
        return web.json_response({})

    async def preflight(request):
        return web.Response(status=204)

    async def page(request):
        return web.FileResponse(os.path.join(WEB_DIR, PAGES[request.path]))

    app = web.Application(middlewares=[headers], client_max_size=4096)
    app.add_routes([web.post("/api/login", login), web.get("/api/data", data),
                    web.post("/api/logout", logout), web.options("/api/{tail:.*}", preflight),
                    *(web.get(path, page) for path in PAGES)])
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    pw, secret = os.environ.get("PASSWORD_HASH", ""), os.environ.get("TOTP_SECRET", "")
    if not pw.startswith("scrypt:") or len(secret) < 32:
        raise SystemExit("PASSWORD_HASH / TOTP_SECRET 이 없습니다. python3 dashboard/setup.py 를 먼저 실행하세요")
    auth = Auth(pw, secret, "/state")
    app = create_app(auth, os.environ["ALLOWED_ORIGIN"], "/data/server/server.json", "/data/trading/snapshot.json")
    web.run_app(app, port=8090, access_log=None)


if __name__ == "__main__":
    main()
