"""환경변수 기반 설정. 값은 .env 에서 읽는다."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _bool(name: str, default: bool) -> bool:
    v = _env(name)
    if not v:
        return default
    return v.lower() in ("1", "true", "yes", "on")


def _hhmm(v: str) -> tuple[int, int]:
    h, m = v.split(":")
    return int(h), int(m)


@dataclass(frozen=True)
class Config:
    # Telegram
    bot_token: str = _env("TELEGRAM_BOT_TOKEN")
    chat_id: int = int(_env("TELEGRAM_CHAT_ID", "0") or 0)
    # 명령·인쇄를 함께 쓸 가족의 chat_id (쉼표로 구분). 자동 알림은 chat_id 로만 간다
    family_chat_ids: tuple[int, ...] = tuple(int(s) for s in _env("TELEGRAM_FAMILY_CHAT_IDS").split(",") if s.strip())

    tz: ZoneInfo = ZoneInfo(_env("TZ", "Asia/Seoul"))
    data_dir: str = _env("DATA_DIR", "/app/data")
    secrets_dir: str = _env("SECRETS_DIR", "/app/secrets")

    # 브리핑 시각: 평일 / 주말·공휴일
    brief_workday: tuple[int, int] = _hhmm(_env("BRIEF_WORKDAY", "08:00"))
    brief_offday: tuple[int, int] = _hhmm(_env("BRIEF_OFFDAY", "10:00"))

    # 날씨 (기상청 / 에어코리아, 공공데이터포털 '일반 인증키(Decoding)')
    data_go_kr_key: str = _env("DATA_GO_KR_KEY")
    location_name: str = _env("LOCATION_NAME", "서울 중구")
    lat: float = float(_env("LOCATION_LAT", "37.5665"))
    lon: float = float(_env("LOCATION_LON", "126.9780"))
    air_station: str = _env("AIR_STATION", "중구")

    # 주식
    watchlist: list[str] = field(
        default_factory=lambda: [s for s in _env("WATCHLIST", "005930.KS,000660.KS").split(",") if s.strip()]
    )

    # Claude (선택) — 비워두면 요약 없이 제목·링크만 보냄
    anthropic_api_key: str = _env("ANTHROPIC_API_KEY")
    llm_model: str = _env("LLM_MODEL", "claude-opus-5-5")

    # Google (선택) — secrets/credentials.json + token.json 있으면 활성화
    google_enabled: bool = _bool("GOOGLE_ENABLED", True)
    mail_since_hour: int = int(_env("MAIL_SINCE_HOUR", "21"))  # 전날 몇 시 이후 메일을 '간밤'으로 볼지

    # 3D 프린터 FlashForge AD5M (선택) — 셋 다 있으면 상태 조회·알림
    ad5m_host: str = _env("AD5M_HOST")
    ad5m_serial: str = _env("AD5M_SERIAL")
    ad5m_check_code: str = _env("AD5M_CHECK_CODE")

    # 삼성 복합기 (선택) — 주소가 있으면 상태 조회·파일 인쇄
    mfp_host: str = _env("MFP_HOST")

    # 서버 모니터링
    rapl_root: str = _env("RAPL_ROOT", "/host/powercap")
    kwh_price: float = float(_env("KWH_PRICE", "150"))  # 원/kWh (추정용)
    hourly_report: bool = _bool("HOURLY_REPORT", True)
    hourly_silent: bool = _bool("HOURLY_SILENT", True)  # 알림음 없이 전송
    docker_socket: str = _env("DOCKER_SOCKET", "/var/run/docker.sock")
    watch_containers: list[str] = field(
        default_factory=lambda: [s for s in _env("WATCH_CONTAINERS", "kis-trader").split(",") if s.strip()]
    )
    alert_cpu_temp: float = float(_env("ALERT_CPU_TEMP", "85"))
    alert_mem_pct: float = float(_env("ALERT_MEM_PCT", "92"))
    alert_disk_pct: float = float(_env("ALERT_DISK_PCT", "90"))

    # 데이터 HDD·hostjobs (호스트 타이머가 남긴 SMART 결과를 읽기 전용으로 읽음)
    hostjobs_dir: str = _env("HOSTJOBS_DIR", "/host/hostjobs")
    data_disk_path: str = _env("DATA_DISK_PATH", "/host/data")
    # 대시보드가 로그인 잠금을 걸면 남기는 파일 (텔레그램 알림용)
    dashboard_alert_path: str = _env("DASHBOARD_ALERT_PATH", "/host/dashboard/alerts.json")
    alert_hdd_temp: float = float(_env("ALERT_HDD_TEMP", "55"))


CFG = Config()
