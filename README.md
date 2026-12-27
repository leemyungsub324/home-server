# home-server

N95 미니PC(Ubuntu) 홈서버 구성. 각 폴더는 독립적으로 `docker compose` 또는 systemd 로 동작한다.

| 폴더 | 내용 |
|---|---|
| [`nextcloud/`](nextcloud) | 개인 클라우드 (Nextcloud 35 + MariaDB + Redis). 파일은 HDD `/srv/data/nextcloud`, DB 는 SSD |
| [`seafile/`](seafile) | 이전 클라우드. 2026-12-26 Nextcloud 로 옮기고 중지 (원본 데이터는 `/srv/data/seafile` 에 보존) |
| [`homebot/`](homebot) | 텔레그램 봇: 아침 브리핑, 서버·HDD 모니터링 경보 |
| [`dashboard/`](dashboard) | 서버·잔고 현황 웹 대시보드 (GitHub Pages 화면 + 로그인 있는 읽기 전용 API) |
| [`hostjobs/`](hostjobs) | 호스트 systemd 타이머: 매일 HDD SMART 점검 → 결과를 homebot 이 읽어 알림 |

## 저장소·네트워크
- 데이터 HDD: 1TB ext4, `/srv/data` (fstab UUID, `noatime,nofail`)
- 외부 접속: Tailscale Funnel — `https://your-host.your-tailnet.ts.net` → `127.0.0.1:8080` (Nextcloud)
  - 켜기: `tailscale funnel --bg 8080` / Tailscale 기기 전용으로 되돌리기: `tailscale serve --bg 8080`

## 새로 설치할 때
```bash
# 1) 비밀값 채우기
cp nextcloud/.env.example nextcloud/.env && nano nextcloud/.env
cp homebot/.env.example homebot/.env && nano homebot/.env
# 2) 서비스 실행
(cd nextcloud && docker compose up -d)
(cd homebot && docker compose up -d --build)
# 3) 호스트 타이머
sudo bash hostjobs/install.sh
```

`.env`, DB, 봇 데이터·토큰, 점검 결과는 `.gitignore` 로 제외되어 있다.
