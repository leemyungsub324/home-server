import asyncio
import base64
import json

from aiohttp.test_utils import TestClient, TestServer

from server import Auth, create_app, hash_password, totp

SECRET = base64.b32encode(b"12345678901234567890").decode()
PW = "correct-horse-battery"


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def test_totp_rfc6238():
    assert totp(SECRET, 59 // 30) == "287082"
    assert totp(SECRET, 1111111109 // 30) == "081804"


def run(tmp_path, scenario):
    clock = Clock()
    auth = Auth(hash_password(PW, b"s" * 16), SECRET, str(tmp_path), clock)
    (tmp_path / "s.json").write_text(json.dumps({"cpu": 1}))

    async def main():
        app = create_app(auth, "https://x.github.io", str(tmp_path / "s.json"), str(tmp_path / "none.json"))
        async with TestClient(TestServer(app)) as c:
            async def login(pw=PW, code=None):
                return await c.post("/api/login", json={"password": pw, "code": code or totp(SECRET, int(clock.t // 30))})
            await scenario(c, login, clock)

    asyncio.run(main())


def test_data_needs_login(tmp_path):
    async def s(c, login, clock):
        assert (await c.get("/api/data")).status == 401
        assert (await c.get("/api/data", headers={"Authorization": "Bearer nope"})).status == 401
        r = await login()
        assert r.status == 200
        h = {"Authorization": "Bearer " + (await r.json())["token"]}
        d = await (await c.get("/api/data", headers=h)).json()
        assert d["server"] == {"cpu": 1} and d["trading"] is None and d["printer"] is None
        (tmp_path / "printer.json").write_text('{"online": false}')
        assert (await (await c.get("/api/data", headers=h)).json())["printer"] == {"online": False}
        clock.t += 13 * 3600
        assert (await c.get("/api/data", headers=h)).status == 401

    run(tmp_path, s)


def test_logout_and_otp_reuse(tmp_path):
    async def s(c, login, clock):
        h = {"Authorization": "Bearer " + (await (await login()).json())["token"]}
        assert (await login()).status == 401          # 같은 OTP 재사용
        assert (await c.post("/api/logout", headers=h)).status == 200
        assert (await c.get("/api/data", headers=h)).status == 401

    run(tmp_path, s)


def test_lockout_blocks_even_correct_password(tmp_path):
    async def s(c, login, clock):
        for _ in range(5):
            assert (await login(pw="wrong")).status == 401
        assert (await login()).status == 429
        assert json.loads((tmp_path / "alerts.json").read_text())["locked_at"] == clock.t
        clock.t += 901
        assert (await login()).status == 200

    run(tmp_path, s)


def test_serves_only_web_files(tmp_path):
    async def s(c, login, clock):
        for path in ("/", "/app.js", "/style.css"):
            r = await c.get(path)
            assert r.status == 200 and r.headers["X-Frame-Options"] == "DENY"
        for path in ("/server.py", "/.env", "/web/app.js"):
            assert (await c.get(path)).status == 404

    run(tmp_path, s)


def test_cors_bad_body_and_no_order_routes(tmp_path):
    async def s(c, login, clock):
        r = await c.options("/api/data")
        assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == "https://x.github.io"
        assert (await c.post("/api/login", data="x")).status == 400
        for path in ("/api/order", "/api/sellall", "/"):
            assert (await c.post(path)).status in (404, 405)   # 조작 경로 없음

    run(tmp_path, s)
