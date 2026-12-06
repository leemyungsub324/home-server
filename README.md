# home-server

N95 미니PC(Ubuntu) 홈서버 구성. 각 폴더는 독립적으로 `docker compose` 또는 systemd 로 동작한다.

| 폴더 | 내용 |
|---|---|
| [`seafile/`](seafile) | 개인 클라우드 (Seafile 12 + MariaDB + Memcached). 파일은 HDD `/srv/data/seafile`, DB 는 SSD |
| [`homebot/`](homebot) | 텔레그램 봇: 아침 브리핑, 서버·HDD 모니터링 경보 |
| [`hostjobs/`](hostjobs) | 호스트 systemd 타이머: 매일 HDD SMART 점검, 매주 Seafile GC → 결과를 homebot 이 읽어 알림 |

## 저장소·네트워크
- 데이터 HDD: 1TB ext4, `/srv/data` (fstab UUID, `noatime,nofail`)
- 외부 접속: Tailscale Funnel — `https://your-host.your-tailnet.ts.net` → `127.0.0.1:8000` (Seafile)
  - 켜기: `tailscale funnel --bg 8000` / Tailscale 기기 전용으로 되돌리기: `tailscale serve --bg 8000`

## 새로 설치할 때
```bash
# 1) 비밀값 채우기
cp seafile/.env.example seafile/.env && nano seafile/.env
cp homebot/.env.example homebot/.env && nano homebot/.env
# 2) 서비스 실행
(cd seafile && docker compose up -d)
(cd homebot && docker compose up -d --build)
# 3) 호스트 타이머
sudo bash hostjobs/install.sh
```

`.env`, DB, 봇 데이터·토큰, 점검 결과는 `.gitignore` 로 제외되어 있다.
