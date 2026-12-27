#!/usr/bin/env python3
"""대시보드 비밀번호와 OTP 를 만들어 dashboard/.env 에 저장한다. 직접 터미널에서 실행하세요."""
import base64
import getpass
import os
import secrets
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "api"))
sys.modules.setdefault("aiohttp", type(sys)("aiohttp")).web = type("web", (), {"Application": object})
from server import hash_password  # noqa: E402

pw = getpass.getpass("새 비밀번호 (12자 이상): ")
if len(pw) < 12:
    sys.exit("12자 이상이어야 합니다")
if pw != getpass.getpass("한 번 더: "):
    sys.exit("두 입력이 다릅니다")
secret = base64.b32encode(secrets.token_bytes(20)).decode()
path = os.path.join(HERE, ".env")
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
    f.write(f"PASSWORD_HASH={hash_password(pw, secrets.token_bytes(16))}\nTOTP_SECRET={secret}\n")
os.chmod(path, 0o600)
print(f"""
저장했습니다: {path}

휴대폰 인증 앱(Google Authenticator 등)에서 '설정 키 입력'을 골라 아래 키를 등록하세요 (시간 기반).
  계정 이름: homeserver
  키: {secret}

이 키는 다시 보여주지 않습니다. 화면을 캡처하거나 다른 곳에 붙여넣지 마세요.""")
