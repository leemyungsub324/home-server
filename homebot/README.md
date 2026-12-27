# homebot — 아침 브리핑 + 홈서버 모니터링 텔레그램 봇

하나의 컨테이너가 다음을 모두 처리합니다.

| 언제 | 무엇을 |
|---|---|
| 1분마다 | RAPL(CPU 패키지 전력)·CPU·RAM·온도를 SQLite 에 기록 (35일 보관) |
| 매시 정각 | 서버 리포트: 1시간 평균·최대 CPU/RAM, 디스크, 컨테이너 상태 (알림음 없음, 전력은 빠짐) |
| 이상 발생 시 | 즉시 경보: CPU 온도, RAM 5분 평균, 디스크, `kis-trader` 컨테이너 중단 (같은 경보는 1시간에 1번) |
| 평일 08:00 / 주말·공휴일 10:00 | 아침 브리핑: 서울 날씨·미세먼지, 미국·국내 지수·환율·VIX·관심종목, 증시 뉴스(Claude 요약), 간밤 메일, 오늘 일정과 7일 일정(겹침 경고), 전력 사용(1시간/1일/1주 Wh·평균 W, 월 요금 추정) |

명령어: `/brief` `/status` `/power` `/disk` `/printer` `/weather` `/market` `/today` `/mail` `/hourly on|off` `/id`

## 설치 순서

```bash
# 0) docker 를 sudo 없이 쓰려면 (한 번만, 재로그인 필요)
sudo usermod -aG docker $USER

# 1) 설정 파일
cp .env.example .env && nano .env      # TELEGRAM_BOT_TOKEN, DATA_GO_KR_KEY 등 입력

# 2) 빌드 & 실행
docker compose up -d --build
docker compose logs -f
```

- `TELEGRAM_CHAT_ID` 를 비워두고 실행한 뒤 봇에게 `/id` 를 보내 값을 받고, `.env` 에 넣고 `docker compose up -d` 로 재시작하세요.
- 로그에 `rapl=[...energy_uj...]` 가 보이면 전력 측정이 정상입니다. `RAPL 읽기 실패` 가 보이면 아래 문제 해결을 참고하세요.

## 가족과 함께 쓰기 (선택)

가족이 봇에게 `/id` 를 보내 받은 번호를 `.env` 의 `TELEGRAM_FAMILY_CHAT_IDS` 에 넣고 `docker compose up -d` 로 재시작합니다. 가족은 `/mail` `/today` `/week` `/hourly` 를 뺀 명령과 인쇄를 쓸 수 있고 답장은 보낸 사람에게 갑니다. 자동 브리핑·알림은 `TELEGRAM_CHAT_ID` 로만 갑니다.

## Google 메일·캘린더 연동 (선택)

1. https://console.cloud.google.com 에서 프로젝트를 만들고 **Gmail API**, **Google Calendar API** 를 사용 설정합니다.
2. OAuth 동의 화면: User type 은 External, 테스트 사용자에 본인 계정을 추가합니다. 그다음 **게시 상태를 '프로덕션'으로 전환**합니다. 테스트 상태로 두면 토큰이 7일마다 만료됩니다.
3. 사용자 인증 정보 → OAuth 클라이언트 ID → **데스크톱 앱**으로 만들고, JSON 을 내려받아 `secrets/credentials.json` 으로 저장합니다.
4. 최초 1회 로그인:
   ```bash
   docker compose run --rm -p 127.0.0.1:8765:8765 homebot python -m app.google_auth
   ```
   출력된 URL 을 이 컴퓨터의 브라우저에서 열고 승인합니다. "확인되지 않은 앱" 경고는 본인 앱이므로 *고급 → 이동* 을 누르면 됩니다. 승인하면 `secrets/token.json` 이 생깁니다.
5. `docker compose restart homebot`

권한은 `gmail.readonly`, `calendar.readonly` 만 요청합니다(읽기 전용).

## 3D 프린터 (FlashForge AD5M, 선택)

`.env` 의 `AD5M_HOST` `AD5M_SERIAL` `AD5M_CHECK_CODE` 를 채우면 `/printer` 로 상태를 보고, 30초마다 확인해 출력 완료·취소·일시정지·오류를 알립니다. 조회만 하며 출력 명령은 보내지 않습니다.

- 펌웨어 커뮤니티 문서 기준 비공식 API 입니다. 펌웨어를 올리면 체크 코드가 바뀌거나 동작이 달라질 수 있습니다.
- 서버와 프린터가 다른 공유기에 있으면, 서버의 Wi-Fi 를 프린터 쪽 공유기에도 연결합니다 (`nmcli device wifi connect`).
- 프린터의 핫스팟이 켜져 있으면 서버에서 닿지 않을 수 있습니다.

## 삼성 복합기 (SL-T2270W, 선택)

`.env` 의 `MFP_HOST` 를 채우면 `/printer` 에 상태·잉크 잔량이 나오고, 봇에 PDF·JPG·PNG 나 사진을 보낸 뒤 설정 버튼을 고른 뒤 인쇄를 누르면 A4 로 인쇄합니다 (최대 20쪽, 20MB).

- PDF: 용지맞춤/채우기, 단면/양면(2쪽 이상, 가로 문서는 짧은 변 넘김), 컬러/흑백. 1쪽이 맨 위에 오도록 마지막 쪽부터 보냅니다.
- 사진: 용지맞춤/채우기/1/2/1/4, 컬러/흑백. 채우기도 가장자리 약 3mm 는 흰 여백이 남습니다.

- 평소에 꺼 두어도 됩니다. 꺼져 있으면 보내지 않고 알려 주며, 켠 뒤 같은 버튼을 다시 누르면 됩니다.
- 시간 안에 끝나지 않은 작업은 취소합니다.
- 봇이 IPP 로 프린터에 직접 보내므로 서버의 CUPS 는 필요 없습니다.

## 인쇄 웹페이지 (printweb)

`http://<서버의 집 안 IP>:8631` 을 열면 로그인 없이 PDF·JPG·PNG 를 인쇄합니다. 봇보다 옵션이 많습니다.

- 미리보기, 여러 파일 합치기, 매수·한 부씩, 쪽 범위, 컬러/흑백, 양면(긴 변·짧은 변), 용지 크기·종류, 방향, 모아찍기(2~16쪽), 여백(테두리 없음 포함), 배율, 품질, 출력 순서
- 대기열·기록: 진행 상황, 취소, 다시 인쇄. 파일과 기록은 컨테이너를 다시 띄우면 사라집니다.
- 한 번에 100쪽·20MB 까지 올리고, 60면(고품질 10면)까지 인쇄합니다.

- 같은 집 네트워크(사설망)와 Tailscale 기기에서만 열립니다. **같은 Wi-Fi 에 있는 사람은 누구나 인쇄할 수 있습니다** (손님 포함).
- 인터넷에 공개하지 않습니다. 이 포트를 `tailscale funnel` 이나 공유기 포트포워딩에 연결하지 마세요.
- 끄기: `docker compose stop printweb`

## 문제 해결

- **RAPL 읽기 실패**: `ls /sys/devices/virtual/powercap/intel-rapl` 로 경로가 있는지 확인합니다. 그래도 안 되면 compose 의 `cap_drop: [ALL]` 을 지우고 다시 시도해 보세요.
- **RAPL 측정 범위**: RAPL 은 CPU 패키지 전력만 잽니다. 메인보드·SSD·전원부 손실은 빠지므로 벽 콘센트 전력은 보통 이보다 몇 W 더 높습니다.
- **날씨 오류 `SERVICE_KEY_IS_NOT_REGISTERED_ERROR`**: 활용신청 승인 후 키가 동작하기까지 1~2시간 걸릴 수 있습니다. **Decoding** 키를 넣었는지도 확인하세요.
- **미세먼지가 안 나옴**: 에어코리아 "대기오염정보" 서비스를 따로 활용신청해야 합니다. 키는 같은 것을 씁니다.

## 데이터 HDD 점검 연동

`../hostjobs` 의 systemd 타이머가 root 로 작업하고 결과 JSON 만 남기면, 봇은 그것을 읽기 전용으로 읽습니다(봇 권한은 그대로).

| 언제 | 무엇을 |
|---|---|
| 매일 06:30 (부팅 5분 후에도) | HDD SMART 점검 → `hostjobs/status/smart.json` |

- 경보: SMART 실패, 재할당·대기·복구불가 섹터 발생/증가, 점검 48시간 이상 중단, HDD 온도 `ALERT_HDD_TEMP`(기본 55°C)·HDD 사용률 `ALERT_DISK_PCT` 초과(1시간에 1번)
- 매시 리포트에 HDD 사용률, 아침 브리핑에 SMART 결과 한 줄, `/disk` 로 상세 조회
- 설치: `sudo bash ../hostjobs/install.sh`
