"""최초 1회 Google 로그인 → secrets/token.json 생성.

실행:  docker compose run --rm -p 127.0.0.1:8765:8765 homebot python -m app.google_auth
출력되는 URL 을 이 컴퓨터의 브라우저에서 열고 승인하면 끝.
"""
import os

from google_auth_oauthlib.flow import InstalledAppFlow

from .google_svc import SCOPES

SECRETS = os.environ.get("SECRETS_DIR", "/app/secrets")


def main() -> None:
    cred = os.path.join(SECRETS, "credentials.json")
    if not os.path.exists(cred):
        raise SystemExit(f"{cred} 가 없습니다. Google Cloud 에서 받은 OAuth 클라이언트(데스크톱 앱) JSON 을 넣어주세요.")
    flow = InstalledAppFlow.from_client_secrets_file(cred, SCOPES)
    creds = flow.run_local_server(host="localhost", bind_addr="0.0.0.0", port=8765, open_browser=False,
                                  authorization_prompt_message="\n아래 URL 을 브라우저에서 여세요:\n{url}\n",
                                  success_message="인증 완료! 이 창을 닫아도 됩니다.",
                                  access_type="offline", prompt="consent")
    path = os.path.join(SECRETS, "token.json")
    with open(path, "w") as f:
        f.write(creds.to_json())
    print(f"저장 완료: {path}")


if __name__ == "__main__":
    main()
