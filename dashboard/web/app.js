"use strict";
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token"), timer = null;
// 서버 주소는 공개 저장소에 적지 않고, 이 브라우저에만 저장한다. 내 Tailscale 주소 형식만 받는다.
const API_FORMAT = /^https:\/\/[a-z0-9-]+\.[a-z0-9-]+\.ts\.net:10000$/;
// 홈서버에서 직접 연 화면이면 접속한 주소가 곧 서버 주소다. 입력 칸은 숨긴다.
const direct = API_FORMAT.test(location.origin);
let apiUrl = direct ? location.origin : localStorage.getItem("apiUrl") || "";
$("api").value = apiUrl;
$("api-row").hidden = direct;
if (!apiUrl) token = null;   // 주소 없이 남은 로그인 정보는 쓰지 않는다

const won = (v) => Math.round(v).toLocaleString("ko-KR") + "원";
const num = (v, d = 0) => v == null ? "-" : Number(v).toLocaleString("ko-KR", { maximumFractionDigits: d });
const sign = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
const ago = (sec) => sec < 90 ? "방금" : sec < 5400 ? `${Math.round(sec / 60)}분 전` : `${Math.round(sec / 3600)}시간 전`;

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function cards(id, items) {
  $(id).replaceChildren(...items.map(([label, value, cls]) => {
    const c = el("div", null, "card");
    c.append(el("small", label), el("b", value, cls));
    return c;
  }));
}
function table(id, head, rows, empty) {
  const tr = (cells, tag) => {
    const r = el("tr");
    r.append(...cells.map((c) => Array.isArray(c) ? el(tag, c[0], c[1]) : el(tag, c)));
    return r;
  };
  $(id).replaceChildren(tr(head, "th"), ...(rows.length ? rows.map((r) => tr(r, "td")) : [tr([empty], "td")]));
}

function renderTrading(t, now) {
  if (!t) {
    $("trading-meta").textContent = "아직 잔고 기록이 없습니다.";
    cards("account", []); $("holdings").replaceChildren(); $("trades").replaceChildren();
    return;
  }
  const age = now - t.updated_at;
  $("trading-meta").textContent = `${ago(age)} 갱신 · 국면 ${t.regime || "-"}`
    + (t.halt_entries ? " · 신규 매수 중단" : "") + (t.holiday ? " · 휴장" : "");
  $("trading-meta").className = age > 1800 ? "meta warn" : "meta";
  const cost = t.holdings.reduce((s, h) => s + h.avg * h.qty, 0);
  const pnl = t.holdings.reduce((s, h) => s + h.price * h.qty, 0) - cost;
  cards("account", [["총평가금액", won(t.equity)], ["예수금", won(t.cash)],
    ["평가손익", cost ? `${pnl > 0 ? "+" : ""}${won(pnl)} (${(pnl / cost * 100).toFixed(2)}%)` : "-", sign(pnl)]]);
  table("holdings", ["종목", "수량", "평단", "현재가", "수익률", "전략"], t.holdings.map((h) =>
    [`${h.name} (${h.code})`, num(h.qty), num(h.avg), num(h.price), [`${h.pnl_rt.toFixed(2)}%`, sign(h.pnl_rt)], h.strat]),
    "보유 종목 없음");
  table("trades", ["시각", "종목코드", "구분", "수량", "가격", "사유"], [...t.trades].reverse().map((r) =>
    [r.time.slice(5, 16), r.code, r.side === "buy" ? "매수" : "매도", num(r.qty), num(r.price), r.why]), "체결 없음");
}

const PRINTER = { ready: "대기", printing: "출력 중", heating: "가열 중", pause: "일시정지", paused: "일시정지",
  pausing: "일시정지 중", busy: "작업 중", completed: "출력 완료", cancel: "취소됨", canceled: "취소됨", error: "오류" };

function renderPrinter(p, now) {
  if (!p) { $("printer-meta").textContent = "아직 프린터 기록이 없습니다."; cards("printer", []); return; }
  const age = now - p.updated_at;
  $("printer-meta").textContent = `${ago(age)} 갱신` + (p.online && p.file ? ` · ${p.file}` : "");
  $("printer-meta").className = age > 120 ? "meta warn" : "meta";
  if (!p.online) { cards("printer", [["상태", "연결 안 됨"]]); return; }
  const temp = (v, target) => `${num(v)}°C` + (target ? ` → ${num(target)}°C` : "");
  const left = (s) => !s ? "-" : s >= 3600 ? `${Math.floor(s / 3600)}시간 ${Math.floor(s % 3600 / 60)}분` : `${Math.ceil(s / 60)}분`;
  const active = ["printing", "heating", "pause", "paused", "pausing", "busy"].includes(p.status);
  cards("printer", [["상태", PRINTER[p.status] || p.status, p.error ? "up" : ""],
    ...(active ? [["진행", `${num((p.progress || 0) * 100)}% (${num(p.layer)}/${num(p.layers)}층)`], ["남은 시간", left(p.remaining_s)]] : []),
    ["노즐", temp(p.nozzle, p.nozzle_target)], ["베드", temp(p.bed, p.bed_target)],
    ...(p.error ? [["오류 코드", p.error, "up"]] : [])]);
}

function renderServer(s, now) {
  if (!s) { $("server-meta").textContent = "아직 서버 기록이 없습니다."; return; }
  const age = now - s.updated_at;
  $("server-meta").textContent = `${ago(age)} 갱신 · 가동 ${Math.floor(s.uptime_s / 86400)}일`;
  $("server-meta").className = age > 300 ? "meta warn" : "meta";
  const disk = (d) => d ? `${num(d.used_gb)} / ${num(d.total_gb)} GB` : "-";
  const sm = s.smart || {};
  cards("server", [["CPU", `${num(s.cpu)}%`], ["RAM", `${num(s.mem)}%`], ["CPU 온도", `${num(s.temp)}°C`],
    ["24시간 평균 전력", `${num(s.avg_w_24h, 1)} W`], ["시스템 디스크", disk(s.system_disk)], ["데이터 HDD", disk(s.data_disk)],
    ["HDD SMART", sm.passed == null ? "-" : sm.passed ? "정상" : "실패", sm.passed === false ? "up" : ""],
    ["HDD 온도", sm.temp_c == null ? "-" : `${sm.temp_c}°C`]]);
  table("containers", ["컨테이너", "상태"], s.containers.map((c) =>
    [c.name, [c.health ? `${c.state} (${c.health})` : c.state, c.state !== "running" || c.health === "unhealthy" ? "up" : ""]]),
    "정보 없음");
}

function show(loggedIn) {
  $("login").hidden = loggedIn;
  $("app").hidden = !loggedIn;
}
function signedOut() {
  token = null;
  sessionStorage.removeItem("token");
  clearTimeout(timer);
  for (const id of ["account", "holdings", "trades", "printer", "server", "containers"]) $(id).replaceChildren();
  show(false);
}
const api = (path, options = {}) => fetch(apiUrl + path, { cache: "no-store", ...options });
const auth = () => ({ Authorization: `Bearer ${token}` });

async function refresh() {
  clearTimeout(timer);
  if (!token) return;
  try {
    const r = await api("/api/data", { headers: auth() });
    if (r.status === 401) return signedOut();
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (!token) return;
    renderTrading(d.trading, d.now);
    renderPrinter(d.printer, d.now);
    renderServer(d.server, d.now);
    $("status").textContent = "";
  } catch {
    $("status").textContent = "서버에 연결하지 못했습니다. 화면은 마지막으로 받은 값입니다.";
  }
  timer = setTimeout(refresh, 15000);
}

$("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("login-error").textContent = "";
  const address = $("api").value.trim().toLowerCase().replace(/\/+$/, "");
  if (!API_FORMAT.test(address)) { $("login-error").textContent = "서버 주소는 https://….ts.net:10000 형식이어야 합니다."; return; }
  apiUrl = address;
  try {
    const r = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: $("password").value, code: $("code").value }) });
    if (r.status === 429) { $("login-error").textContent = "잠시 잠겼습니다. 15분 뒤 다시 시도하세요."; return; }
    if (!r.ok) { $("login-error").textContent = "비밀번호 또는 인증 코드가 맞지 않습니다."; return; }
    token = (await r.json()).token;
    sessionStorage.setItem("token", token);
    localStorage.setItem("apiUrl", apiUrl);
    $("password").value = $("code").value = "";
    show(true);
    refresh();
  } catch {
    $("login-error").textContent = "서버에 연결하지 못했습니다.";
  }
});
$("logout").addEventListener("click", async () => {
  try { await api("/api/logout", { method: "POST", headers: auth() }); } catch { /* 화면은 그대로 로그아웃 */ }
  signedOut();
});
show(Boolean(token));
refresh();
