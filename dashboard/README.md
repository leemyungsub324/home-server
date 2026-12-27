# dashboard

서버 상태와 계좌 잔고를 보는 웹 화면. 화면과 데이터 모두 홈서버가 내보낸다 (`https://<기기>.<테일넷>.ts.net:10000`). GitHub Pages 화면도 같이 쓸 수 있다.

```
kis-trader ─ snapshot.json ─┐ (읽기 전용)
homebot    ─ server.json·printer.json ──┴→ dashboard API ─ Tailscale Funnel :10000 ← github.io 화면
```

- API 컨테이너에는 KIS 키·토큰·텔레그램 토큰이 없고, 주문 기능도 없다.
- 로그인: 비밀번호 + 인증 앱 6자리. 15분 안에 5번 틀리면 15분 잠금 + 텔레그램 알림. 로그인은 12시간 유지.
- 홈서버 주소로 직접 열면 주소 입력이 없다. GitHub Pages 에서는 화면에서 입력한다 (코드에 적지 않는다).
- GitHub 에는 화면 코드만 있고 데이터·비밀값은 올라가지 않는다.

## 설치
```bash
python3 dashboard/setup.py                        # 비밀번호·OTP 만들기 (직접 실행)
mkdir -p homebot/data/public kis-trader/data/public
(cd homebot && docker compose up -d --build)
(cd kis-trader && docker compose up -d --build)   # 장이 닫힌 시간에
(cd dashboard && docker compose up -d --build)
tailscale funnel --bg --https=10000 127.0.0.1:8090   # 인터넷 공개
```

끄기: `tailscale funnel --https=10000 off`

## 화면 배포
`web/` 내용을 `gh-pages` 브랜치에 올린다:
```bash
git subtree split --prefix dashboard/web -b gh-pages && git push -f origin gh-pages
```

## 테스트
```bash
docker build --target test dashboard
```
