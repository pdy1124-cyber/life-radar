#!/usr/bin/env python3
"""생활경제 레이더 데이터 수집기.

GitHub Actions(또는 로컬)에서 아래 환경변수를 읽어 공공 API를 호출하고
data/*.json 을 갱신합니다. 키가 없으면 그 데이터는 건너뛰고 기존 샘플
JSON을 그대로 둡니다(사이트는 계속 동작).

환경변수
  DATA_GO_KR_KEY : 공공데이터포털 일반 인증키(Encoding)
  FINLIFE_KEY    : 금융감독원 금융상품한눈에 auth 키
  ECOS_KEY       : 한국은행 ECOS 인증키
  ODCLOUD_KEY    : (선택) api.odcloud.kr 키. 없으면 DATA_GO_KR_KEY 사용

사용
  python scripts/collect.py            # 수집 후 data/*.json 갱신
  python scripts/collect.py --dry-run  # 네트워크 호출/기록 없이 키 상태만 출력
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import math
import os
import random
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
KST = dt.timezone(dt.timedelta(hours=9))

DATA_KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
FINLIFE_KEY = os.environ.get("FINLIFE_KEY", "").strip()
ECOS_KEY = os.environ.get("ECOS_KEY", "").strip()
ODCLOUD_KEY = os.environ.get("ODCLOUD_KEY", "").strip() or DATA_KEY
OPINET_KEY = os.environ.get("OPINET_KEY", "").strip()
KIWOOM_SUMMARY_FILE = os.environ.get("KIWOOM_SUMMARY_FILE", "").strip()

DRY_RUN = "--dry-run" in sys.argv
COLLECTOR_VERSION = "1.3.1"

# HTTP 재시도·백오프 정책 (2026-12-29 실거래 API RemoteDisconnected 대응)
# RemoteDisconnected·연결 리셋·타임아웃·5xx/429 같은 일시적 실패만 재시도한다.
HTTP_RETRIES = 3                 # 최초 1회 + 재시도 3회 = 최대 4회 시도
HTTP_BACKOFF_BASE = 1.5          # 지수 백오프 기본 지연(초)
HTTP_BACKOFF_CAP = 12.0          # 1회 대기 상한(초)
HTTP_TOTAL_TIMEOUT = 90.0        # 요청 1건의 전체 시도 예산(초) — 초과하면 재시도 중단
HTTP_RETRYABLE_STATUS = (408, 425, 429)

# --only=<데이터셋> 지정 시 그 데이터만 갱신한다(예: --only=stocks).
ONLY = ""
for _i, _arg in enumerate(sys.argv):
    if _arg == "--only" and _i + 1 < len(sys.argv):
        ONLY = sys.argv[_i + 1].strip()
    elif _arg.startswith("--only="):
        ONLY = _arg.split("=", 1)[1].strip()

KMA = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"
KMA_WARN = "https://apis.data.go.kr/1360000/WthrWrnInfoService"
AIRKOREA = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc"
ASTRO = "https://apis.data.go.kr/B090041/openapi/service"
TOUR = "https://apis.data.go.kr/B551011/KorService2"
RTMS = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade"
BID = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
CUSTOMS = "https://apis.data.go.kr/1220000/Itemtrade"
FINLIFE = "https://finlife.fss.or.kr/finlifeapi"
ECOS = "https://ecos.bok.or.kr/api/StatisticSearch"
ODCLOUD = "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1/getAPTLttotPblancDetail"

DISTRICTS = [
    ("11380", "서울 은평구"),
    ("11440", "서울 마포구"),
    ("11350", "서울 노원구"),
    ("41135", "성남시 분당구"),
    ("11710", "서울 송파구"),
]

TRADE_ITEMS = [
    ("8542", "반도체"),
    ("8703", "자동차"),
    ("2710", "석유제품"),
    ("8901", "선박"),
    ("8517", "무선통신기기"),
]

STATE: list[dict] = []


# --------------------------------------------------------------------------
# 공통 유틸
# --------------------------------------------------------------------------

def log(msg: str) -> None:
    print(msg, flush=True)


def note(dataset: str, state: str, message: str = "") -> None:
    # at — 이번 실행에서 그 데이터를 실제로 관측/수집한 시각(콘텐츠 생성 시각과 구분한다).
    STATE.append({"dataset": dataset, "state": state, "message": message,
                  "at": dt.datetime.now(KST).isoformat(timespec="seconds")})
    log(f"[{dataset}] {state} {message}".rstrip())


def read_json(name: str, default=None):
    path = DATA / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(name: str, payload) -> None:
    if DRY_RUN:
        log(f"  (dry-run) {name} 기록 생략")
        return
    path = DATA / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"  → data/{name} 갱신")


def encode_service_key(key: str) -> str:
    """Encoding 키는 그대로, 붙여넣은 Decoding 키는 인코딩해서 넣는다."""
    return key if "%" in key else urllib.parse.quote_plus(key)


def _is_retryable_error(exc: BaseException) -> bool:
    """일시적 연결 끊김·타임아웃·5xx/429 인지 판별한다(키·승인 등 4xx는 제외)."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in HTTP_RETRYABLE_STATUS or 500 <= exc.code <= 599
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, ssl.SSLCertVerificationError):
            return False
        return isinstance(reason, OSError)
    return isinstance(exc, (
        http.client.RemoteDisconnected, http.client.BadStatusLine, http.client.IncompleteRead,
        ConnectionError, TimeoutError, socket.timeout, ssl.SSLEOFError,
    ))


def _http_backoff(attempt: int) -> float:
    """attempt(0부터)번째 실패 뒤 대기 초 — 지수 증가 + equal jitter."""
    ceiling = min(HTTP_BACKOFF_CAP, HTTP_BACKOFF_BASE * (2 ** attempt))
    return round(ceiling / 2.0 + random.uniform(0.0, ceiling / 2.0), 2)


def _http_get(url: str, timeout: int = 25, retries: int = HTTP_RETRIES) -> tuple[int, bytes]:
    """GET 요청 1건 — 일시적 실패는 지수 백오프(+지터)로 재시도하고 (status, raw)를 돌려준다.

    HTTPError(응답은 왔지만 오류)는 5xx/408/425/429 만 재시도하고 4xx 는 즉시 반환한다.
    재시도를 모두 소진하면 로그를 남기고 마지막 예외를 그대로 올린다(호출부가 기존 값을 유지).
    """
    attempts = max(1, int(retries) + 1)
    started = time.monotonic()
    last_exc: BaseException | None = None
    base_url = url.split("?", 1)[0]
    for attempt in range(attempts):
        elapsed = time.monotonic() - started
        remaining = HTTP_TOTAL_TIMEOUT - elapsed
        if attempt > 0 and remaining <= 1.0:
            log(f"  총 시도 예산 {HTTP_TOTAL_TIMEOUT:.0f}초 초과 — 재시도 중단 ({base_url})")
            break
        attempt_timeout = max(1.0, min(float(timeout), remaining))
        req = urllib.request.Request(url, headers={"User-Agent": "life-radar-collector/1.1"})
        try:
            with urllib.request.urlopen(req, timeout=attempt_timeout) as res:
                return getattr(res, "status", 200), res.read()
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            except Exception:  # noqa: BLE001
                raw = b""
            if _is_retryable_error(exc) and attempt + 1 < attempts:
                delay = _http_backoff(attempt)
                log(f"  재시도 {attempt + 1}/{attempts - 1} — HTTP {exc.code} · {delay:.2f}초 후 ({base_url})")
                time.sleep(delay)
                continue
            if _is_retryable_error(exc):
                log(f"  요청 실패 — HTTP {exc.code}, 재시도 {attempts - 1}회 소진 "
                    f"({time.monotonic() - started:.1f}초, {base_url})")
            return exc.code, raw
        except Exception as exc:  # noqa: BLE001
            if not _is_retryable_error(exc):
                raise
            last_exc = exc
            if attempt + 1 >= attempts:
                log(f"  요청 실패 — {type(exc).__name__}: {exc} (재시도 {attempts - 1}회 소진, "
                    f"{time.monotonic() - started:.1f}초, {base_url})")
                raise
            delay = _http_backoff(attempt)
            log(f"  재시도 {attempt + 1}/{attempts - 1} — {type(exc).__name__}: {exc} · {delay:.2f}초 후")
            time.sleep(delay)
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("요청 실패")


def get_json(url: str, timeout: int = 25, retries: int = HTTP_RETRIES):
    status, raw_bytes = _http_get(url, timeout=timeout, retries=retries)
    raw = raw_bytes.decode("utf-8", "replace")
    text = raw.strip()
    if not text.startswith("{") and not text.startswith("["):
        # 공공 API 오류는 XML·평문으로 오는 경우가 많다.
        m = re.search(r"<(?:returnAuthMsg|errMsg|cmmMsgHeader>\s*<errMsg)>([^<]+)<", raw)
        msg = m.group(1).strip() if m else text[:160]
        raise ValueError(f"HTTP {status}: {msg}")
    payload = json.loads(text)
    if "OpenAPI_ServiceResponse" in payload:
        head = payload["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        raise ValueError(
            f"HTTP {status}: {head.get('errMsg', '')} {head.get('returnAuthMsg', '')} "
            f"(code {head.get('returnReasonCode', '?')})".strip()
        )
    if status >= 400 or "RESULT" in payload:
        message = (payload.get("RESULT") or {}).get("MESSAGE") or payload.get("message") or ""
        if message:
            raise ValueError(f"HTTP {status}: {message}")
    return payload


def api_json(base: str, params: dict, key: str | None = "") -> dict:
    parts = []
    if key:
        parts.append("serviceKey=" + encode_service_key(key))
    parts.extend(f"{k}={urllib.parse.quote_plus(str(v))}" for k, v in params.items())
    return get_json(base + "?" + "&".join(parts))


def api_xml_items(base: str, params: dict, key: str | None = "") -> list[dict]:
    """XML만 돌려주는 오픈API(예: 국토부 실거래·관세청 수출입실적)를 dict 목록으로 바꾼다."""
    import xml.etree.ElementTree as ET

    parts = []
    if key:
        parts.append("serviceKey=" + encode_service_key(key))
    parts.extend(f"{k}={urllib.parse.quote_plus(str(v))}" for k, v in params.items())
    url = base + "?" + "&".join(parts)
    status, raw_bytes = _http_get(url, timeout=30, retries=HTTP_RETRIES)
    raw = raw_bytes.decode("utf-8", "replace")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        if status >= 400:
            raise ValueError(f"HTTP {status}: {raw.strip()[:160]}")
        raise
    code_el = root.find(".//header/resultCode")
    code = (code_el.text or "").strip() if code_el is not None else "00"
    if code not in ("00", "0", "000", "0000"):
        msg_el = root.find(".//header/resultMsg")
        raise ValueError(f"{code} {(msg_el.text or '').strip() if msg_el is not None else ''}".strip())
    out: list[dict] = []
    for item in root.iter("item"):
        row = {}
        for child in item:
            if child.tag not in row:
                row[child.tag] = (child.text or "").strip()
        if row:
            out.append(row)
    return out


def items_of(payload: dict) -> list[dict]:
    body = (payload or {}).get("response", {}).get("body", {})
    items = body.get("items", {})
    if isinstance(items, dict):
        item = items.get("item", [])
    else:
        item = items or []
    if isinstance(item, dict):
        item = [item]
    return item or []


def header_of(payload: dict) -> dict:
    return (payload or {}).get("response", {}).get("header", {}) or {}


def check(payload: dict) -> None:
    code = str(header_of(payload).get("resultCode", "00"))
    if code not in ("00", "0", "0000"):
        raise ValueError(f"{code} {header_of(payload).get('resultMsg', '').strip()}")


def to_int(value, default=0):
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return default


def to_float(value, default=0.0):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default


def today_kst() -> dt.date:
    return dt.datetime.now(KST).date()


def ym(date: dt.date) -> str:
    return f"{date.year:04d}{date.month:02d}"


def norm_date(value) -> str:
    """'2026-12-14', '2026.12.14', '20261214' 를 모두 'YYYYMMDD'로 맞춘다."""
    return "".join(ch for ch in str(value or "") if ch.isdigit())[:8]


# --------------------------------------------------------------------------
# 1. ECOS — 기준금리 · 소비자물가 · 원/달러
# --------------------------------------------------------------------------

def ecos_time(d: dt.date, cycle: str) -> str:
    """ECOS가 주기별로 요구하는 날짜 표기로 맞춘다(일=D는 YYYYMMDD, 월=M은 YYYYMM)."""
    if cycle == "D":
        return d.strftime("%Y%m%d")
    if cycle == "W":
        return d.strftime("%Y%m%d")
    if cycle == "Q":
        return f"{d.year:04d}Q{(d.month - 1) // 3 + 1}"
    if cycle == "A":
        return f"{d.year:04d}"
    if cycle == "S":
        return f"{d.year:04d}S{1 if d.month <= 6 else 2}"
    return ym(d)


def ecos_rows(stat: str, cycle: str, item: str, count: int = 15) -> list[dict]:
    """최근 count개 관측치. ECOS는 요청 구간의 '앞에서부터' 행을 주므로,
    넉넉한 구간을 요청한 뒤 뒤에서 잘라 쓴다(그대로 쓰면 오래된 값이 잡힌다)."""
    end = today_kst()
    span_days = count * 2 + 20 if cycle in ("D", "W") else 31 * (count + 2)
    start = end - dt.timedelta(days=span_days)
    fetch = max(100, count + 10)
    path = f"/{encode_service_key(ECOS_KEY)}/json/kr/1/{fetch}/{stat}/{cycle}/{ecos_time(start, cycle)}/{ecos_time(end, cycle)}/{item}"
    payload = get_json(ECOS + path)
    if "StatisticSearch" not in payload:
        result = payload.get("RESULT", {})
        raise ValueError(f"{result.get('CODE', '')} {result.get('MESSAGE', '')}".strip() or str(payload)[:160])
    rows = payload["StatisticSearch"].get("row", [])
    rows = sorted(rows, key=lambda r: str(r.get("TIME", "")))
    return rows[-count:] if rows else []


def _cpi_yoy_history(rows: list[dict]) -> list[dict]:
    """월별 지수에서 전년동월비(%) 흐름을 계산해 미니 차트용으로 돌려준다."""
    out = []
    for k in range(12, len(rows)):
        base_value = to_float(rows[k - 12].get("DATA_VALUE"))
        if not base_value:
            continue
        out.append({"date": str(rows[k].get("TIME", ""))[:6],
                    "value": round((to_float(rows[k].get("DATA_VALUE")) / base_value - 1) * 100, 2)})
    return out[-12:]


def collect_macro() -> None:
    if not ECOS_KEY:
        note("macro", "skipped", "ECOS_KEY 없음 — 샘플 유지")
        return
    try:
        rate = ecos_rows("722Y001", "M", "0101000", 14)  # 기준금리(월) — 미니 차트용 12개월
        cpi = ecos_rows("901Y009", "M", "0", 26)          # 소비자물가지수 총지수(월, 2020=100)
        fx = ecos_rows("731Y001", "D", "0000001", 22)     # 원/미국달러 매매기준율(일)

        items = []
        if rate:
            latest = rate[-1]
            prev = rate[-2] if len(rate) > 1 else latest
            items.append({
                "id": "base_rate",
                "label": "기준금리",
                "value": f"{to_float(latest.get('DATA_VALUE')):.2f}",
                "unit": "%",
                "change": f"{to_float(latest.get('DATA_VALUE')) - to_float(prev.get('DATA_VALUE')):.2f}",
                "change_dir": "up" if to_float(latest["DATA_VALUE"]) > to_float(prev["DATA_VALUE"]) else
                              "down" if to_float(latest["DATA_VALUE"]) < to_float(prev["DATA_VALUE"]) else "flat",
                "change_note": "전월 대비",
                "detail": f"한국은행 기준금리 · {str(latest.get('TIME', ''))[:4]}년 {str(latest.get('TIME', ''))[4:]}월",
                "period": f"{str(latest.get('TIME', ''))[:4]}-{str(latest.get('TIME', ''))[4:6]}",
                "cadence": "monthly",
                "stat_code": "722Y001 / 0101000",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
                "history": [{"date": str(r.get("TIME", ""))[:6], "value": to_float(r.get("DATA_VALUE"))}
                            for r in rate[-12:]],
            })
        if cpi:
            latest = cpi[-1]
            year_ago = cpi[-13] if len(cpi) >= 13 else cpi[0]
            yoy = (to_float(latest["DATA_VALUE"]) / to_float(year_ago["DATA_VALUE"], 1) - 1) * 100
            prev_yoy = None
            if len(cpi) >= 14:
                prev_yoy = (to_float(cpi[-2]["DATA_VALUE"]) / to_float(cpi[-14]["DATA_VALUE"], 1) - 1) * 100
            change = yoy - prev_yoy if prev_yoy is not None else 0
            items.append({
                "id": "cpi",
                "label": "소비자물가 상승률",
                "value": f"{yoy:.1f}",
                "unit": "%",
                "change": f"{change:+.1f}",
                "change_dir": "up" if change > 0 else "down" if change < 0 else "flat",
                "change_note": "전월 상승률 대비",
                "detail": f"전년동월비 · {latest.get('TIME', '')[:4]}년 {latest.get('TIME', '')[-2:]}월 (지수 {latest.get('DATA_VALUE', '')})",
                "period": f"{str(latest.get('TIME', ''))[:4]}-{str(latest.get('TIME', ''))[4:6]}",
                "cadence": "monthly",
                "stat_code": "901Y009 / 0",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
                "history": _cpi_yoy_history(cpi),
            })
        if fx:
            latest = fx[-1]
            prev = fx[-2] if len(fx) > 1 else latest
            diff = to_float(latest["DATA_VALUE"]) - to_float(prev["DATA_VALUE"])
            fx_day = norm_date(latest.get("TIME", ""))
            fx_label = f"{fx_day[:4]}-{fx_day[4:6]}-{fx_day[6:]}" if len(fx_day) == 8 else str(latest.get("TIME", ""))
            items.append({
                "id": "usdkrw",
                "label": "원/달러 환율",
                "value": f"{to_float(latest['DATA_VALUE']):,.2f}",
                "unit": "원",
                "change": f"{diff:+,.2f}",
                "change_dir": "up" if diff > 0 else "down" if diff < 0 else "flat",
                "change_note": "전일 대비",
                "detail": f"매매기준율 · {fx_label}",
                "date": fx_label,
                "period": fx_label,
                "cadence": "daily",
                "stat_code": "731Y001 / 0000001",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
                "history": [{"date": norm_date(r.get("TIME", "")), "value": to_float(r.get("DATA_VALUE"))}
                            for r in fx[-20:]],
            })

        if len(items) < 2:
            raise ValueError("응답 항목이 부족합니다")
        write_json("macro.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
            "source": "한국은행 ECOS",
            "items": items,
        })
        note("macro", "ok", f"{len(items)}개 지표")
    except Exception as exc:  # noqa: BLE001
        note("macro", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 2. finlife — 예적금·대출 금리
# --------------------------------------------------------------------------

FINLIFE_KINDS = [
    ("depositProductsSearch", "정기예금"),
    ("savingProductsSearch", "적금"),
    ("mortgageLoanProductsSearch", "주택담보대출"),
    ("creditLoanProductsSearch", "개인신용대출"),
]

# 유형별로 사이트에 남길 개수. 전체를 금리순으로 한 번에 자르면 예적금(특판 고금리)이
# 대출을 전부 밀어내므로 유형별로 나눠 남긴다. 합계 60개로 페이지 용량은 그대로 둔다.
FINLIFE_QUOTA = {"정기예금": 15, "적금": 15, "주택담보대출": 15, "개인신용대출": 15}


def loan_rates(opt: dict) -> tuple[float, float]:
    """대출 옵션에서 (최저, 최고) 금리. 주택담보는 lend_rate_*, 신용대출은 신용등급별 crdt_grad_*."""
    lo = to_float(opt.get("lend_rate_min"), 0)
    if lo > 0:
        return lo, max(lo, to_float(opt.get("lend_rate_max"), lo))
    grads = [to_float(v, 0) for k, v in opt.items() if str(k).startswith("crdt_grad_")]
    grads = [g for g in grads if g > 0]
    return (min(grads), max(grads)) if grads else (0, 0)


def collect_rates() -> None:
    if not FINLIFE_KEY:
        note("rates", "skipped", "FINLIFE_KEY 없음 — 샘플 유지")
        return
    try:
        by_type: dict[str, list[dict]] = {label: [] for _, label in FINLIFE_KINDS}
        for kind, label in FINLIFE_KINDS:
            payload = get_json(
                f"{FINLIFE}/{kind}.json?auth={encode_service_key(FINLIFE_KEY)}"
                f"&topFinGrpNo=020000&pageNo=1"
            )
            result = payload.get("result", {})
            if str(result.get("err_cd")) not in ("000", "0"):
                log(f"  finlife {kind}: {result.get('err_cd')} {result.get('err_msg')}")
                continue
            base = result.get("baseList", []) or []
            options = result.get("optionList", []) or []
            by_code: dict[str, list[dict]] = {}
            for opt in options:
                # 개인신용대출은 기준·가산·가감조정금리 행까지 오므로 실제 적용 대출금리만 쓴다.
                if label == "개인신용대출" and opt.get("crdt_lend_rate_type_nm") not in (None, "", "대출금리"):
                    continue
                by_code.setdefault(str(opt.get("fin_prdt_cd", "")), []).append(opt)
            for pr in base:
                code = str(pr.get("fin_prdt_cd", ""))
                bank = pr.get("kor_co_nm", "")
                name = pr.get("fin_prdt_nm", "")
                for opt in by_code.get(code, [])[:2]:
                    if label == "주택담보대출":
                        r1, r2 = loan_rates(opt)
                        term = "·".join(x for x in (opt.get("mrtg_type_nm"), opt.get("lend_rate_type_nm")) if x) or "—"
                    elif label == "개인신용대출":
                        r1, r2 = loan_rates(opt)
                        term = pr.get("crdt_prdt_type_nm") or opt.get("crdt_lend_rate_type_nm") or "—"
                    else:
                        term = f"{opt.get('save_trm', '')}개월"
                        r1 = to_float(opt.get("intr_rate"), 0)
                        r2 = to_float(opt.get("intr_rate2"), r1) or r1
                    if r1 <= 0:
                        continue
                    by_type[label].append({
                        "type": label,
                        "bank": bank,
                        "product": name,
                        "term": term,
                        "rate_min": round(min(r1, r2), 2),
                        "rate_max": round(max(r1, r2), 2),
                        "channel": "인터넷" if pr.get("join_way") in ("인터넷", "스마트폰") else (pr.get("join_way") or "영업점"),
                    })
        products = []
        for label, rows in by_type.items():
            # 예적금은 금리 높은 순, 대출은 낮은 순(유리한 조건)으로 유형별 상한만큼 남긴다.
            rows.sort(key=lambda p: p["rate_min"] if "대출" in p["type"] else -p["rate_max"])
            products.extend(rows[:FINLIFE_QUOTA.get(label, 15)])
        if not products:
            raise ValueError("상품 목록이 비었습니다")
        counts = {k: sum(1 for p in products if p["type"] == k) for k in by_type}
        write_json("rates.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "금융감독원 금융상품한눈에 (finlife.fss.or.kr)",
            "notice": "금융회사 공시 기준값입니다. 실제 우대금리·한도는 개인 조건에 따라 달라집니다.",
            "products": products,
        })
        note("rates", "ok", f"{len(products)}개 상품 " + "/".join(f"{k} {v}" for k, v in counts.items()))
    except Exception as exc:  # noqa: BLE001
        note("rates", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 3. 국토부 실거래가
# --------------------------------------------------------------------------

def collect_realestate() -> None:
    if not DATA_KEY:
        note("realestate", "skipped", "DATA_GO_KR_KEY 없음 — 샘플 유지")
        return
    try:
        rows = []
        base = today_kst().replace(day=1)
        months = [(base - dt.timedelta(days=31 * i)) for i in range(3)]
        for code, name in DISTRICTS:
            for month in months:
                payload = api_xml_items(
                    RTMS + "/getRTMSDataSvcAptTrade",
                    {"pageNo": 1, "numOfRows": 200, "LAWD_CD": code,
                     "DEAL_YMD": ym(month)},
                    DATA_KEY,
                )
                for it in payload:
                    amount = to_int(it.get("dealAmount"))
                    if amount <= 0:
                        continue
                    date = f"{to_int(it.get('dealYear')):04d}-{to_int(it.get('dealMonth')):02d}-{to_int(it.get('dealDay')):02d}"
                    rows.append({
                        "district": name,
                        "dong": it.get("umdNm", ""),
                        "complex": it.get("aptNm", ""),
                        "area": round(to_float(it.get("excluUseAr")), 2),
                        "floor": to_int(it.get("floor")),
                        "price": amount,
                        "date": date,
                        "build_year": to_int(it.get("buildYear")),
                    })
        if not rows:
            raise ValueError("실거래 항목이 없습니다(최근 2개월 미신고 가능)")
        rows.sort(key=lambda r: r["date"], reverse=True)
        kept = rows[:120]
        write_json("realestate.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "국토교통부 아파트 매매 실거래가 (RTMSDataSvcAptTradeDev)",
            "notice": "계약일로부터 30일 이내 신고되므로 최근 1~2개월은 비어 보일 수 있습니다.",
            "units": {"price": "만원", "area": "㎡"},
            "districts": [{"code": c, "name": n} for c, n in DISTRICTS],
            "items": kept,
        })
        note("realestate", "ok", f"{len(kept)}건")
    except Exception as exc:  # noqa: BLE001
        note("realestate", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 4. 청약홈
# --------------------------------------------------------------------------

def pick(row: dict, *keys, default=""):
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def collect_applyhome() -> None:
    if not ODCLOUD_KEY:
        note("applyhome", "skipped", "ODCLOUD_KEY 없음 — 샘플 유지")
        return
    try:
        payload = get_json(
            f"{ODCLOUD}?page=1&perPage=200&serviceKey={encode_service_key(ODCLOUD_KEY)}"
        )
        rows = payload.get("data", []) or []
        if not rows:
            raise ValueError("공고가 없습니다")
        items = []
        for row in rows:
            start = norm_date(pick(row, "SPSPLY_RCEPT_BGNDE", "GNRL_RCEPT_BGNDE", "RCEPT_BGNDE", default=""))
            end = norm_date(pick(row, "SPSPLY_RCEPT_ENDDE", "GNRL_RCEPT_ENDDE", "RCEPT_ENDDE", default=""))
            if len(start) != 8:
                continue
            items.append({
                "name": pick(row, "HOUSE_NM", default="분양 공고"),
                "region": pick(row, "SUBSCRPT_AREA_CODE_NM", "HSSPLY_ADRES", default=""),
                "type": pick(row, "HOUSE_SECD_NM", default="분양"),
                "units": to_int(pick(row, "TOT_SUPLY_HSHLDCO", default=0)),
                "apply_start": f"{start[:4]}-{start[4:6]}-{start[6:]}",
                "apply_end": f"{end[:4]}-{end[4:6]}-{end[6:]}" if len(end) == 8 else f"{start[:4]}-{start[4:6]}-{start[6:]}",
                "winner": (lambda w: f"{w[:4]}-{w[4:6]}-{w[6:]}" if len(w) == 8 else "")(norm_date(pick(row, "PRZWNER_PRESNATN_DE", default=""))),
                "price": "",
            })
        items.sort(key=lambda r: r["apply_start"])
        if not items:
            raise ValueError("접수 일정 항목이 없습니다")
        # API는 최신순으로 200건만 주므로, 그중 마감이 지나지 않은 공고만 남긴다.
        today = today_kst().isoformat()
        upcoming = [it for it in items if it["apply_end"] >= today]
        if not upcoming:
            upcoming = sorted(items, key=lambda r: r["apply_start"], reverse=True)[:20]  # 전부 지난 경우 최근 것
        items = upcoming
        write_json("applyhome.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "청약홈 (api.odcloud.kr ApplyhomeInfoDetailSvc.getAPTLttotPblancDetail)",
            "notice": "청약홈 공고 기준입니다. 세부 자격·일정은 공고 원문을 확인하세요.",
            "items": items[:60],
        })
        note("applyhome", "ok", f"{len(items)}건")
    except Exception as exc:  # noqa: BLE001
        note("applyhome", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 5. 관세청 수출입
# --------------------------------------------------------------------------

def collect_trade() -> None:
    if not DATA_KEY:
        note("trade", "skipped", "DATA_GO_KR_KEY 없음 — 샘플 유지")
        return
    try:
        base = today_kst().replace(day=1)
        # API 제한: 조회기간 1년 이내 — 11개월 전 1일부터 이번 달까지(12개월)
        start = (base - dt.timedelta(days=1)).replace(day=1)
        for _ in range(10):
            start = (start - dt.timedelta(days=1)).replace(day=1)
        # 전년 동월 비교용으로 한 해 전 같은 창을 따로 조회한다(요청당 1년 제한)
        prev_start = start.replace(year=start.year - 1)
        prev_end = base.replace(year=base.year - 1)

        def month_sums(hs: str, from_month: dt.date, to_month: dt.date) -> dict[str, int]:
            sums: dict[str, int] = {}
            rows = api_xml_items(
                CUSTOMS + "/getItemtradeList",
                {"strtYymm": ym(from_month), "endYymm": ym(to_month), "hsSgn": hs,
                 "numOfRows": 400, "pageNo": 1},
                DATA_KEY,
            )
            for it in rows:
                raw_month = str(pick(it, "year", "Year", default="")).replace(".", "-").strip()
                parts = raw_month.split("-")
                if len(parts) < 2 or not parts[0].isdigit():
                    continue
                month = f"{int(parts[0]):04d}-{int(parts[1]):02d}"
                value = to_int(pick(it, "expDlr", "ExpDlr", default=0))
                if value <= 0:
                    continue
                # expDlr은 달러 원단위 → 데이터 파일 단위(백만 달러)로 환산해 저장한다.
                sums[month] = round(sums.get(month, 0) + value / 1_000_000, 1)
            return sums

        by_month: dict[str, dict] = {}
        semi_prev: dict[str, int] = {}
        for hs, name in TRADE_ITEMS:
            sums = month_sums(hs, start, base)
            prev_sums = month_sums(hs, prev_start, prev_end)
            if hs == "8542":
                semi_prev = prev_sums
            for month, value in sorted(sums.items()):
                slot = by_month.setdefault(month, {"month": month, "semiconductor": 0, "items": {}})
                if hs == "8542":
                    # HS 8542는 10단위 세부코드로 나뉘어 오므로 월별 합산한다.
                    slot["semiconductor"] += value
                prev_value = prev_sums.get(f"{int(month[:4]) - 1}-{month[5:]}")
                slot["items"][name] = {"name": name, "hs": hs, "value": value, "prev": prev_value or 0}
        if not by_month:
            raise ValueError("수출입 항목이 없습니다")
        ordered = [by_month[k] for k in sorted(by_month)]
        for m in ordered:
            y, mo = m["month"].split("-")
            prev_semi = semi_prev.get(f"{int(y) - 1}-{mo}")
            if prev_semi:
                m["yoy_semiconductor"] = round((m["semiconductor"] / prev_semi - 1) * 100, 1)
            else:
                m["yoy_semiconductor"] = 0.0
            # 전체 수출은 조회한 품목 합계(국가 전체 수출이 아님).
            m["total"] = round(sum(i["value"] for i in m["items"].values()), 1)

        months = ordered[-6:]
        latest = months[-1]
        items = []
        total_latest = sum(i["value"] for i in latest["items"].values()) or 1
        for name, data in latest["items"].items():
            prev_key = f"{int(latest['month'][:4]) - 1}-{latest['month'][5:]}"
            prev_value = (by_month.get(prev_key) or {}).get("items", {}).get(name, {}).get("value") or data.get("prev") or 0
            items.append({
                "name": name,
                "hs": data["hs"],
                "value": data["value"],
                "yoy": round((data["value"] / prev_value - 1) * 100, 1) if prev_value else 0.0,
                "share": round(data["value"] / total_latest * 100, 1),
            })
        items.sort(key=lambda r: -r["value"])
        write_json("trade.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "관세청 수출입무역통계 (Itemtrade.getItemtradeList)",
            "unit": "백만 달러",
            "notice": "확정치 기준입니다. ‘전체 수출’은 조회한 품목 합계이며 국가 전체 수출과 다릅니다.",
            "months": [{k: m[k] for k in ("month", "semiconductor", "total", "yoy_semiconductor")} for m in months],
            "items": items,
        })
        note("trade", "ok", f"{len(months)}개월 · {len(items)}품목")
    except Exception as exc:  # noqa: BLE001
        note("trade", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 6. 나라장터
# --------------------------------------------------------------------------

def collect_bids() -> None:
    if not DATA_KEY:
        note("bids", "skipped", "DATA_GO_KR_KEY 없음 — 샘플 유지")
        return
    try:
        now = dt.datetime.now(KST)
        # 02 서비스는 조회기간 6일까지만 받는다(초과 시 resultCode 07).
        # 공고게시일시 기준이라, 이미 게시되고 마감일이 남은 공고를 잡으려면 과거 게시분도 함께 본다.
        items = []
        seen: set[tuple[str, str]] = set()
        window_start = now - dt.timedelta(days=12)
        deadline = now + dt.timedelta(days=6)
        while window_start < deadline:
            window_end = min(window_start + dt.timedelta(days=6), deadline)
            for page in (1, 2, 3):
                payload = api_json(
                    BID + "/getBidPblancListInfoServc02",
                    {"pageNo": page, "numOfRows": 100, "inqryDiv": 1,
                     "inqryBgnDt": window_start.strftime("%Y%m%d%H%M"),
                     "inqryEndDt": window_end.strftime("%Y%m%d%H%M"), "type": "json"},
                    DATA_KEY,
                )
                check(payload)
                rows_page = items_of(payload)
                if not rows_page:
                    break
                for it in rows_page:
                    raw_close = str(pick(it, "bidClseDt", default="")).strip()
                    title = pick(it, "bidNtceNm", default="")
                    d8 = norm_date(raw_close)
                    if not title or len(d8) != 8:
                        continue
                    # 이미 마감된 공고는 제외(마감 시각까지 고려)
                    close_key = f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"
                    tm_chk = re.search(r"(\d{1,2}):(\d{2})", raw_close)
                    if tm_chk:
                        close_dt = f"{close_key} {int(tm_chk.group(1)):02d}:{tm_chk.group(2)}"
                        if close_dt < now.strftime("%Y-%m-%d %H:%M"):
                            continue
                    elif close_key < now.strftime("%Y-%m-%d"):
                        continue
                    key = (title, d8)
                    if key in seen:
                        continue
                    seen.add(key)
                    time_part = ""
                    tm = re.search(r"(\d{1,2}):(\d{2})", raw_close)
                    if tm:
                        time_part = f" {int(tm.group(1)):02d}:{tm.group(2)}"
                    items.append({
                        "title": title,
                        "org": pick(it, "dminsttNm", "ntceInsttNm", default=""),
                        "category": "용역",
                        "close": f"{d8[:4]}-{d8[4:6]}-{d8[6:]}{time_part}",
                        "price": to_int(pick(it, "presmptPrce", "asignBdgtAmt", default=0)),
                    })
            window_start = window_end
        items.sort(key=lambda r: r["close"])
        if not items:
            raise ValueError("공고가 없습니다")
        write_json("bids.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "나라장터 입찰공고 (BidPublicInfoService02.getBidPblancListInfoServc02)",
            "notice": "용역 공고 기준 샘플 링크입니다. 실제 입찰은 나라장터 원문 공고를 확인하세요.",
            "items": items[:30],
        })
        note("bids", "ok", f"{len(items)}건")
    except Exception as exc:  # noqa: BLE001
        note("bids", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 7. 공휴일
# --------------------------------------------------------------------------

def collect_holidays() -> None:
    if not DATA_KEY:
        note("holidays", "skipped", "DATA_GO_KR_KEY 없음 — 샘플 유지")
        return
    try:
        year = today_kst().year
        years = [year, year + 1]  # 연말에 다음 해 공휴일이 비지 않도록 두 해를 함께 받는다
        items, seen, failed_years = [], set(), []
        for y in years:
            try:
                payload = api_json(
                    ASTRO + "/SpcdeInfoService/getRestDeInfo",
                    {"solYear": y, "numOfRows": 100, "pageNo": 1, "_type": "json"},
                    DATA_KEY,
                )
                check(payload)
            except Exception as exc:  # noqa: BLE001 — 다음 해 미공개·일시 오류는 치명적이지 않다
                failed_years.append(f"{y}({type(exc).__name__})")
                continue
            for it in items_of(payload):
                raw = str(it.get("locdate", ""))
                if len(raw) != 8 or raw in seen:
                    continue
                seen.add(raw)
                items.append({
                    "date": f"{raw[:4]}-{raw[4:6]}-{raw[6:]}",
                    "name": it.get("dateName", ""),
                })
        if not items:
            raise ValueError("공휴일이 없습니다")
        items.sort(key=lambda x: x["date"])
        write_json("holidays.json", {
            "year": year,
            "years": [y for y in years if not any(f.startswith(f"{y}(") for f in failed_years)],
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "source": "한국천문연구원 특일정보 (SpcdeInfoService.getRestDeInfo)",
            "items": items,
        })
        got_years = [y for y in years if not any(f.startswith(f"{y}(") for f in failed_years)]
        note("holidays", "ok", f"{len(items)}일 · {'+'.join(str(y) for y in got_years)}년"
             + (f" · 미수신 {','.join(failed_years)}" if failed_years else ""))
    except Exception as exc:  # noqa: BLE001
        note("holidays", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 8. 필드데이 — 기상청·에어코리아·일출일몰·TourAPI
# --------------------------------------------------------------------------

def to_grid(lat: float, lon: float) -> tuple[int, int]:
    RE, GRID = 6371.00877, 5.0
    SLAT1, SLAT2 = 30.0, 60.0
    OLON, OLAT = 126.0, 38.0
    XO, YO = 43, 136
    D = math.pi / 180.0
    re = RE / GRID
    slat1, slat2 = SLAT1 * D, SLAT2 * D
    olon, olat = OLON * D, OLAT * D
    sn = math.tan(math.pi * 0.25 + slat2 * 0.5) / math.tan(math.pi * 0.25 + slat1 * 0.5)
    sn = math.log(math.cos(slat1) / math.cos(slat2)) / math.log(sn)
    sf = math.tan(math.pi * 0.25 + slat1 * 0.5)
    sf = math.pow(sf, sn) * math.cos(slat1) / sn
    ro = math.tan(math.pi * 0.25 + olat * 0.5)
    ro = re * sf / math.pow(ro, sn)
    ra = math.tan(math.pi * 0.25 + lat * D * 0.5)
    ra = re * sf / math.pow(ra, sn)
    theta = lon * D - olon
    if theta > math.pi:
        theta -= 2 * math.pi
    if theta < -math.pi:
        theta += 2 * math.pi
    theta *= sn
    return int(ra * math.sin(theta) + XO + 0.5), int(ro - ra * math.cos(theta) + YO + 0.5)


def village_base(now: dt.datetime) -> tuple[str, str]:
    times = [2, 5, 8, 11, 14, 17, 20, 23]
    for t in reversed(times):
        candidate = now.replace(hour=t, minute=0, second=0, microsecond=0)
        if now >= candidate + dt.timedelta(minutes=10):
            return candidate.strftime("%Y%m%d"), f"{t:02d}00"
    prev = (now - dt.timedelta(days=1)).replace(hour=23, minute=0)
    return prev.strftime("%Y%m%d"), "2300"


SKY = {"1": "맑음", "3": "구름많음", "4": "흐림"}
PTY = {"1": "비", "2": "비/눈", "3": "눈", "4": "소나기"}


def collect_fieldday() -> None:
    if not DATA_KEY:
        note("fieldday", "skipped", "DATA_GO_KR_KEY 없음 — 샘플 유지")
        return
    current = read_json("fieldday.json", {}) or {}
    courses = current.get("courses", [])
    if not courses:
        note("fieldday", "error", "data/fieldday.json 에 골프장 목록이 없습니다")
        return
    default_id = current.get("default_course") or courses[0]["id"]
    course = next((c for c in courses if c["id"] == default_id), courses[0])
    try:
        now = dt.datetime.now(KST)
        nx, ny = to_grid(float(course["lat"]), float(course["lon"]))
        base_date, base_time = village_base(now)
        payload = api_json(
            KMA + "/getVilageFcst",
            {"pageNo": 1, "numOfRows": 500, "dataType": "JSON",
             "base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny},
            DATA_KEY,
        )
        check(payload)
        slots: dict[str, dict] = {}
        for it in items_of(payload):
            key = f"{it.get('fcstDate')} {it.get('fcstTime')}"
            slots.setdefault(key, {})[it.get("category")] = it.get("fcstValue")
        target = now.strftime("%Y%m%d")
        hours = []
        for key in sorted(slots):
            if key[:8] != target:
                continue
            values = slots[key]
            if values.get("TMP") is None:
                continue
            sky = SKY.get(str(values.get("SKY")), "맑음")
            if str(values.get("PTY", "0")) in PTY:
                sky = PTY[str(values.get("PTY"))]
            hours.append({
                "time": f"{key[9:11]}:00",
                "temp": round(to_float(values.get("TMP"))),
                "wind": round(to_float(values.get("WSD")), 1),
                "precip": to_int(values.get("POP")),
                "sky": sky,
            })
        if not hours:
            raise ValueError("단기예보 시간대 항목이 없습니다")

        air = None
        try:
            sido = (course.get("region", "서울").split(" ")[0]) or "서울"
            air_payload = api_json(
                AIRKOREA + "/getCtprvnRltmMesureDnsty",
                {"returnType": "json", "numOfRows": 100, "pageNo": 1,
                 "sidoName": sido, "ver": "1.3"},
                DATA_KEY,
            )
            rows = items_of(air_payload)
            valid = [r for r in rows if str(r.get("pm10Value", "-")) not in ("-", "")]
            # 골프장 소재지와 가까운 측정소를 우선한다.
            STATION_HINTS = {
                "용인": ["김량장동", "수지", "기흥", "모현읍"],
                "성남": ["정자동", "수내동", "판교"],
                "이천": ["부발읍", "장호원읍"],
                "중구": ["영종", "운서"],
                "연수": ["송도", "동춘"],
                "원주": ["지정면", "문막읍", "반곡동"],
                "서귀포": ["성산읍", "남원읍"],
                "군산": ["신풍동(군산)", "소룡동"],
                "해남": ["해남읍"],
            }
            hints = []
            for token in course.get("region", "").split(" "):
                hints.extend(STATION_HINTS.get(token, []))
            pick_row = next(
                (r for h in hints for r in valid if str(r.get("stationName", "")).startswith(h)),
                None,
            ) or (valid[0] if valid else None)
            if pick_row:
                grade_code = str(pick_row.get("pm10Grade", ""))
                air = {
                    "pm10": to_int(pick_row.get("pm10Value")),
                    "pm25": to_int(pick_row.get("pm25Value")),
                    "grade": {"1": "좋음", "2": "보통", "3": "나쁨", "4": "매우나쁨"}.get(grade_code, "—"),
                    "station": pick_row.get("stationName", sido),
                }
        except Exception as exc:  # noqa: BLE001
            log(f"  에어코리아 건너뜀: {exc}")

        alert = None
        try:
            stn_map = {"서울": "108", "부산": "159", "대구": "143", "인천": "108", "광주": "156",
                       "대전": "133", "울산": "159", "세종": "133", "경기": "108", "강원": "105",
                       "충북": "131", "충남": "133", "전북": "146", "전남": "156", "경북": "143",
                       "경남": "159", "제주": "159"}
            stn = stn_map.get((course.get("region", "").split(" ")[0]), "108")
            warn_payload = api_json(
                KMA_WARN + "/getWthrWrnList",
                {"numOfRows": 10, "pageNo": 1, "dataType": "JSON", "stnId": stn},
                DATA_KEY,
            )
            rows = items_of(warn_payload)
            if rows:
                latest = rows[0]
                alert = {
                    "type": str(latest.get("title") or latest.get("t1") or "특보").strip(),
                    "text": " ".join(str(latest.get("content") or latest.get("t2") or "").split())[:160],
                }
            else:
                alert = {"type": "없음", "text": "발효 중인 기상특보가 없습니다."}
        except Exception as exc:  # noqa: BLE001
            log(f"  기상특보 건너뜀: {exc}")

        sun = None
        try:
            place = (course.get("region", "서울").split(" ") + [""])[1] or (course.get("region", "서울").split(" ")[0])
            sun_payload = api_json(
                ASTRO + "/RiseSetInfoService/getAreaRiseSetInfo",
                {"locdate": now.strftime("%Y%m%d"), "location": place, "_type": "json"},
                DATA_KEY,
            )
            rows = items_of(sun_payload)
            if not rows:  # 도 단위 명칭은 미지원 — 서울로 재시도
                sun_payload = api_json(
                    ASTRO + "/RiseSetInfoService/getAreaRiseSetInfo",
                    {"locdate": now.strftime("%Y%m%d"), "location": "서울", "_type": "json"},
                    DATA_KEY,
                )
                rows = items_of(sun_payload)
            if rows:
                rise = str(rows[0].get("sunrise", "")).strip().zfill(4)
                sset = str(rows[0].get("sunset", "")).strip().zfill(4)
                sun = {"sunrise": f"{rise[:2]}:{rise[2:]}", "sunset": f"{sset[:2]}:{sset[2:]}"}
        except Exception as exc:  # noqa: BLE001
            log(f"  일출·일몰 건너뜀: {exc}")

        nearby = []
        try:
            tour_payload = api_json(
                TOUR + "/locationBasedList2",
                {"numOfRows": 5, "pageNo": 1, "MobileOS": "ETC", "MobileApp": "LifeRadar",
                 "_type": "json", "mapX": course["lon"], "mapY": course["lat"],
                 "radius": 5000, "arrange": "E", "contentTypeId": 39},
                DATA_KEY,
            )
            for it in items_of(tour_payload)[:3]:
                dist = to_int(it.get("dist")) / 1000
                nearby.append({"name": it.get("title", ""), "kind": "식당", "distance": f"{dist:.1f}km"})
        except Exception as exc:  # noqa: BLE001
            log(f"  TourAPI 건너뜀: {exc}")

        current["weather"] = {
            "course_id": course["id"],
            "date": now.strftime("%Y-%m-%d"),
            "issued": f"기상청 단기예보 {base_date[4:6]}.{base_date[6:]} {base_time[:2]}:{base_time[2:]} 발표",
            "hours": hours,
            "air": air or current.get("weather", {}).get("air"),
            "alert": alert or current.get("weather", {}).get("alert", {"type": "없음", "text": "발효 중인 기상특보가 없습니다."}),
            "sun": sun or current.get("weather", {}).get("sun"),
            "nearby": nearby or current.get("weather", {}).get("nearby", []),
            "field_note": current.get("weather", {}).get("field_note", ""),
        }
        current["mode"] = "live"
        current["as_of"] = now.strftime("%Y-%m-%d")
        write_json("fieldday.json", current)
        note("fieldday", "ok", f"{course['name']} {len(hours)}시간 · 에어코리아 {'O' if air else 'X'} · TourAPI {len(nearby)}곳")
    except Exception as exc:  # noqa: BLE001
        note("fieldday", "error", f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# 9. 시장·유가 — 코스피·코스닥(네이버 금융), 국제유가(FRED), 국내 휘발유(오피넷)
# --------------------------------------------------------------------------
# 인증키 없이 공개 시세로 받는다. 한 항목이 실패해도 받은 항목만 갱신하고
# 나머지는 기존 값을 유지한다(전부 실패하면 파일을 건드리지 않는다).

NAVER_POLL = "https://polling.finance.naver.com/api/realtime/domestic/index/{code}"
NAVER_BASIC = "https://m.stock.naver.com/api/index/{code}/basic"
NAVER_FCHART = "https://fchart.stock.naver.com/sise.nhn"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
OPINET = "https://www.opinet.co.kr/api/avgAllPrice.do"

INDICES = [("KOSPI", "코스피"), ("KOSDAQ", "코스닥"), ("KPI200", "코스피 200")]
OILS = [
    ("DCOILWTICO", "WTI", "달러/배럴"),
    ("DCOILBRENTEU", "브렌트유", "달러/배럴"),
    ("POILDUBUSDM", "두바이유", "달러/배럴"),
]
FUEL_CODES = [("B027", "휘발유"), ("D047", "경유")]


def get_text(url: str, timeout: int = 25, encoding: str = "utf-8") -> str:
    status, raw_bytes = _http_get(url, timeout=timeout, retries=HTTP_RETRIES)
    if status >= 400:
        raise ValueError(f"HTTP {status}: {raw_bytes.decode(encoding, 'replace').strip()[:160]}")
    return raw_bytes.decode(encoding, "replace")


# --------------------------------------------------------------------------
# KRX 거래 세션 — 공식 휴장일(config/krx_calendar.json) + 원본 시세 상태
#   닷 검토 패키지(market_semantics.classify)의 session 계약:
#   verified, phase(OPEN/POST_CLOSE/PRE_OPEN/HOLIDAY), expected_date,
#   open_at, close_at, next_open_at
# --------------------------------------------------------------------------

KRX_CALENDAR_FILE = ROOT / "config" / "krx_calendar.json"
MARKET_STALE_MINUTES = 15
_KRX_CAL: dict | None = None


def parse_number(value):
    """숫자만 통과. 결측('', '.', '-', None)과 실제 0을 구분한다."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).replace(",", "").strip()
    if not text or text in (".", "-", "--", "N/A", "NaN", "nan"):
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def parse_aware(value) -> dt.datetime | None:
    """시간대가 붙은 ISO 시각만 통과한다. 시간대가 없으면 추측하지 않는다."""
    if not value:
        return None
    try:
        t = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def krx_calendar() -> dict:
    global _KRX_CAL
    if _KRX_CAL is None:
        try:
            payload = json.loads(KRX_CALENDAR_FILE.read_text(encoding="utf-8"))
            _KRX_CAL = payload if isinstance(payload, dict) else {}
        except (OSError, ValueError) as exc:
            log(f"  KRX 휴장일 달력 없음/형식 오류: {exc}")
            _KRX_CAL = {}
    return _KRX_CAL


def _krx_bounds(day: dt.date, cal: dict):
    std = cal.get("standard_session") or {}
    spec = (cal.get("special_sessions") or {}).get(day.isoformat()) or {}

    def at(hhmm):
        try:
            hh, mm = str(hhmm).split(":")
            return dt.datetime(day.year, day.month, day.day, int(hh), int(mm), tzinfo=KST)
        except (ValueError, AttributeError):
            return None

    return at(spec.get("open") or std.get("open")), at(spec.get("close") or std.get("close"))


def _krx_session_day(day: dt.date, cal: dict):
    """True/False. 그 해 휴장일 목록이 없으면 None(확인 불가 → fail closed)."""
    holidays = cal.get("holidays") or {}
    year_map = holidays.get(str(day.year))
    if not isinstance(year_map, dict) or not year_map:
        return None
    if day.weekday() >= 5:
        return False
    return day.isoformat() not in year_map


def _krx_step(day: dt.date, cal: dict, step: int):
    for _ in range(40):
        day = day + dt.timedelta(days=step)
        flag = _krx_session_day(day, cal)
        if flag is None:
            return None
        if flag:
            return day
    return None


def _krx_unverified(note_text: str) -> dict:
    return {"verified": False, "phase": "", "expected_date": "", "open_at": "", "close_at": "",
            "next_open_at": "", "source": "KRX 휴장일(공식)", "note": note_text}


def krx_session(now: dt.datetime | None = None) -> dict:
    """검증된 KRX 휴장일(config/krx_calendar.json)로 국내 증시 세션을 만든다.
    달력이 없거나 유효기간이 지났거나 그 해 휴장일이 없으면 verified=False → classify 가 STALE 처리."""
    now = (now or dt.datetime.now(KST)).astimezone(KST)
    cal = krx_calendar()
    verified_through = str(cal.get("verified_through") or "")
    if not cal or not verified_through:
        return _krx_unverified("KRX 휴장일 달력 없음")
    today = now.date()
    if today.isoformat() > verified_through:
        return _krx_unverified(f"KRX 휴장일 달력 유효기간({verified_through}) 경과")
    is_session = _krx_session_day(today, cal)
    if is_session is None:
        return _krx_unverified(f"KRX 휴장일 목록 없음({today.year})")
    base = {"source": "한국거래소(KRX) 휴장일", "calendar_fetched_at": str(cal.get("fetched_at") or "")}
    if is_session:
        opened, closed = _krx_bounds(today, cal)
        nxt = _krx_step(today, cal, 1)
        nxt_open = _krx_bounds(nxt, cal)[0] if nxt else None
        if not (opened and closed and nxt_open):
            return _krx_unverified("KRX 거래시간·다음 거래일 확인 불가")
        if now < opened:
            prev = _krx_step(today, cal, -1)
            p_open, p_close = _krx_bounds(prev, cal) if prev else (None, None)
            if not (p_open and p_close):
                return _krx_unverified("직전 거래일 확인 불가")
            return dict(base, verified=True, phase="PRE_OPEN", expected_date=prev.isoformat(),
                        open_at=p_open.isoformat(), close_at=p_close.isoformat(),
                        next_open_at=opened.isoformat())
        phase = "OPEN" if now < closed else "POST_CLOSE"
        return dict(base, verified=True, phase=phase, expected_date=today.isoformat(),
                    open_at=opened.isoformat(), close_at=closed.isoformat(),
                    next_open_at=nxt_open.isoformat())
    prev = _krx_step(today, cal, -1)
    nxt = _krx_step(today, cal, 1)
    if not prev or not nxt:
        return _krx_unverified("직전·다음 거래일 확인 불가")
    p_open, p_close = _krx_bounds(prev, cal)
    nxt_open = _krx_bounds(nxt, cal)[0]
    if not (p_open and p_close and nxt_open):
        return _krx_unverified("KRX 거래시간 확인 불가")
    return dict(base, verified=True, phase="HOLIDAY", expected_date=prev.isoformat(),
                open_at=p_open.isoformat(), close_at=p_close.isoformat(),
                next_open_at=nxt_open.isoformat())


def naver_history(code: str, count: int = 22) -> list[dict]:
    """fchart XML(EUC-KR)의 data="YYYYMMDD|시가|고가|저가|종가|거래량"에서 종가 흐름을 읽는다.
    당일 행은 장중 현재가일 수 있으므로 원본 그대로 두고, 확정 종가 여부는
    market_semantics.final_history / classify 상태로만 판단한다."""
    raw = get_text(f"{NAVER_FCHART}?symbol={code}&timeframe=day&count={count}&requestType=0",
                   encoding="euc-kr")
    rows = []
    for m in re.finditer(r'data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|', raw):
        rows.append({"date": f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}",
                     "close": round(to_float(m.group(5)), 2)})
    # 공식 KRX 거래일 목록과 어긋나는 행(휴장일 행)은 이력에서 제거한다(확인 가능한 연도만).
    cal = krx_calendar()
    kept = []
    for row in rows:
        try:
            d = dt.date.fromisoformat(row["date"])
        except ValueError:
            continue
        if _krx_session_day(d, cal) is False:
            continue
        kept.append(row)
    return kept


def naver_index(code: str, name: str) -> dict:
    """지수 시세. 원본 상태(marketStatus)와 시세 시각(localTradedAt)을 그대로 보존하고,
    결측은 0으로 바꾸지 않는다. 종가 여부는 krx_session + classify 가 판정한다."""
    now = dt.datetime.now(KST)
    observed_at = now.isoformat(timespec="seconds")
    try:
        history = naver_history(code)
    except Exception as exc:  # noqa: BLE001 — 차트가 없어도 시세는 살린다(확정 종가 판정은 STALE)
        log(f"  {name} 일별 차트 건너뜀: {exc}")
        history = []
    quote: dict = {}
    quote_via = ""
    try:
        payload = get_json(NAVER_POLL.format(code=code), timeout=15)
        datas = payload.get("datas") or []
        if datas:
            quote = datas[0]
            quote_via = "polling"
    except Exception as exc:  # noqa: BLE001
        log(f"  {name} 실시간 시세 실패: {exc}")
    if not quote:
        try:
            basic = get_json(NAVER_BASIC.format(code=code), timeout=15)
            quote = basic if isinstance(basic, dict) else {}
            quote_via = "basic"
        except Exception as exc:  # noqa: BLE001
            log(f"  {name} 기본 시세도 실패: {exc}")
            quote = {}
    if not quote:
        raise ValueError("시세를 읽지 못했습니다")

    value = parse_number(quote.get("closePrice"))
    change = parse_number(quote.get("compareToPreviousClosePrice"))
    pct = parse_number(quote.get("fluctuationsRatio"))
    if value is None or value <= 0:
        raise ValueError("지수 값을 읽지 못했습니다")

    parsed = parse_aware(quote.get("localTradedAt"))
    quote_at = parsed.astimezone(KST).isoformat(timespec="seconds") if parsed else None
    trade_date = parsed.astimezone(KST).date().isoformat() if parsed else None
    ex = quote.get("stockExchangeType") or {}
    provider_session = {
        "start": str(ex.get("startTime") or ""),
        "end": str(ex.get("endTime") or ""),
        "close_send": str(ex.get("closePriceSendTime") or ""),
        "delay_min": to_int(ex.get("delayTime") or 0),
        "zone": str(ex.get("zoneId") or ""),
    }
    raw_status = str(quote.get("marketStatus") or "").strip().upper()
    move = change if change is not None else 0
    return {
        "id": code,
        "name": name,
        "value": round(value, 2),
        "change": None if change is None else round(change, 2),
        "change_pct": None if pct is None else round(pct, 2),
        "dir": "up" if move > 0 else "down" if move < 0 else "flat",
        "volume": to_int(quote.get("accumulatedTradingVolume") or 0),
        "date": trade_date,
        "source_status": raw_status,
        "market_status": raw_status,
        "quote_at": quote_at,
        "observed_at": observed_at,
        "fetch_state": "ok",
        "quote_via": quote_via,
        "provider_session": provider_session,
        "history": history[-20:],
        "source": "네이버 금융",
        "source_url": "https://finance.naver.com/sise/",
    }


# --------------------------------------------------------------------------
# 주식 — 코스피·코스닥 지수, 관심종목 시세, 가상매매 평가·실현손익, 실계좌 연결 상태
# --------------------------------------------------------------------------

NAVER_STOCK_POLL = "https://polling.finance.naver.com/api/realtime/domestic/stock/{code}"
NAVER_STOCK_BASIC = "https://m.stock.naver.com/api/stock/{code}/basic"
PORTFOLIO_FILE = ROOT / "config" / "portfolio.json"

def read_portfolio() -> dict:
    """config/portfolio.json — 종목·수량·평단·매도 기록(공개 저장소, 비밀값 없음)."""
    try:
        payload = json.loads(PORTFOLIO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log(f"  portfolio.json 없음/형식 오류: {exc}")
        return {}
    return payload if isinstance(payload, dict) else {}


def clean_code(value) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(value or "") or "").strip()


def naver_stock(code: str, fallback_name: str = "") -> dict:
    """종목 현재가. 실시간(polling) → 기본(basic) 순으로 시도한다."""
    code = clean_code(code)
    if not code:
        raise ValueError("종목코드가 비어 있습니다")
    now = dt.datetime.now(KST)
    observed_at = now.isoformat(timespec="seconds")
    quote: dict = {}
    try:
        payload = get_json(NAVER_STOCK_POLL.format(code=code), timeout=12, retries=1)
        datas = payload.get("datas") or []
        if datas:
            quote = datas[0]
    except Exception:  # noqa: BLE001 — 실시간이 막히면 기본 응답으로 넘어간다
        quote = {}
    if not quote:
        quote = get_json(NAVER_STOCK_BASIC.format(code=code), timeout=15)

    price = parse_number(quote.get("closePrice"))
    if price is None or price <= 0:
        raise ValueError("현재가를 읽지 못했습니다")
    change = parse_number(quote.get("compareToPreviousClosePrice"))
    pct = parse_number(quote.get("fluctuationsRatio"))
    exchange = str((quote.get("stockExchangeType") or {}).get("nameKor") or "").strip()
    if exchange in ("코스피", "KOSPI"):
        market = "KOSPI"
    elif exchange in ("코스닥", "KOSDAQ"):
        market = "KOSDAQ"
    else:
        market = "KOSDAQ" if str(quote.get("sosok") or "").strip() == "1" else "KOSPI"
    try:
        history = naver_history(code, 21)
    except Exception:  # noqa: BLE001 — 차트가 없어도 시세는 살린다
        history = []
    parsed = parse_aware(quote.get("localTradedAt"))
    quote_at = parsed.astimezone(KST).isoformat(timespec="seconds") if parsed else None
    trade_date = parsed.astimezone(KST).date().isoformat() if parsed else None
    raw_status = str(quote.get("marketStatus") or "").strip().upper()
    move = change if change is not None else 0
    return {
        "code": code,
        "name": str(quote.get("stockName") or fallback_name or code).strip(),
        "market": market,
        "price": round(price, 2),
        "change": None if change is None else round(change, 2),
        "change_pct": None if pct is None else round(pct, 2),
        "dir": "up" if move > 0 else "down" if move < 0 else "flat",
        "volume": to_int(quote.get("accumulatedTradingVolumeRaw") or quote.get("accumulatedTradingVolume") or 0),
        "date": trade_date,
        "source_status": raw_status,
        "market_status": raw_status,
        "quote_at": quote_at,
        "observed_at": observed_at,
        "fetch_state": "ok",
        "traded_at": quote_at or "",
        "history": history[-20:],
        "source": "네이버 금융",
        "source_url": f"https://finance.naver.com/item/main.naver?code={code}",
    }


def build_positions(raw_positions: list, quotes: dict, slots: int) -> dict:
    """보유 종목 → 평가금액·평가손익·수익률. 현재가를 못 받은 종목은 따로 표시한다."""
    rows, unknown = [], []
    for i, item in enumerate(raw_positions or []):
        if not isinstance(item, dict):
            continue
        code = clean_code(item.get("code"))
        quote = quotes.get(code)
        if not quote:
            unknown.append({"code": code or f"#{i + 1}", "name": str(item.get("name") or "")[:40]})
            continue
        qty = to_float(item.get("qty"))
        avg = to_float(item.get("avg_price"))
        cost = qty * avg
        value = qty * quote["price"]
        pnl = value - cost
        rows.append({
            "code": code,
            "name": quote["name"],
            "market": quote["market"],
            "qty": qty,
            "avg_price": round(avg, 2),
            "price": quote["price"],
            "change_pct": quote["change_pct"],
            "cost": round(cost),
            "value": round(value),
            "pnl": round(pnl),
            "pnl_pct": round((pnl / cost * 100) if cost else 0.0, 2),
            "opened": str(item.get("opened") or "")[:10],
            "memo": str(item.get("memo") or "")[:80],
            "history": quote.get("history") or [],
        })
    cost_sum = sum(r["cost"] for r in rows)
    value_sum = sum(r["value"] for r in rows)
    pnl_sum = value_sum - cost_sum
    return {
        "slots": slots,
        "used": len(rows),
        "unknown": unknown,
        "positions": rows,
        "totals": {
            "cost": round(cost_sum),
            "value": round(value_sum),
            "pnl": round(pnl_sum),
            "pnl_pct": round((pnl_sum / cost_sum * 100) if cost_sum else 0.0, 2),
        },
    }


def build_realized(trades: list) -> dict:
    """매도 기록 → 실현손익. 수수료·세금은 기록에 있으면 빼고 계산한다."""
    rows = []
    for item in trades or []:
        if not isinstance(item, dict):
            continue
        qty = to_float(item.get("qty"))
        buy = to_float(item.get("buy_price"))
        sell = to_float(item.get("sell_price"))
        fee = to_float(item.get("fee"))
        tax = to_float(item.get("tax"))
        if not (qty and buy and sell):
            continue
        pnl = (sell - buy) * qty - fee - tax
        rows.append({
            "code": clean_code(item.get("code")),
            "name": str(item.get("name") or item.get("code") or "")[:40],
            "qty": qty,
            "buy_price": round(buy, 2),
            "sell_price": round(sell, 2),
            "fee": round(fee),
            "tax": round(tax),
            "pnl": round(pnl),
            "pnl_pct": round(((sell - buy) * qty - fee - tax) / (buy * qty) * 100, 2) if buy * qty else 0.0,
            "sold_at": str(item.get("sold_at") or "")[:10],
            "memo": str(item.get("memo") or "")[:80],
        })
    rows.sort(key=lambda r: r["sold_at"], reverse=True)
    total = sum(r["pnl"] for r in rows)
    wins = sum(1 for r in rows if r["pnl"] > 0)
    losses = sum(1 for r in rows if r["pnl"] < 0)
    return {"total": round(total), "count": len(rows), "wins": wins, "losses": losses,
            "win_rate": round((wins / len(rows) * 100) if rows else 0.0, 1), "trades": rows}


def mask_account(value: str) -> str:
    """계좌번호는 마지막 2자리만 남긴다. 화면·저장소 어디에도 전체 번호를 남기지 않는다."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) < 4:
        return "****-**-**"
    return "*" * (len(digits) - 2) + digits[-2:]


def kiwoom_account(cfg: dict) -> dict:
    """키움 실계좌 — 서버의 브리지(scripts/kiwoom_bridge.py)가 남긴 요약만 읽는다.

    브리지가 없거나 실패하면 「미연동」으로 표시하고, 계좌번호·금액은 만들지 않는다.
    금액은 account.publish_amounts 가 켜져 있을 때만 싣는다(공개 저장소).
    """
    publish = bool(cfg.get("publish_amounts"))
    out = {
        "broker": str(cfg.get("broker") or "키움"),
        "source": "키움 REST API",
        "state": "missing",
        "publish_amounts": publish,
        "masked_account": "****-**-**",
        "checked_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "note": "수집 서버의 키움 브리지(scripts/kiwoom_bridge.py)가 아직 요약을 남기지 않았습니다 — 미연동 표시",
        "read_only": True,
        "order_capable": False,
    }
    path = Path(os.environ.get("KIWOOM_SUMMARY_FILE", "") or "")
    if path and path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log(f"  키움 요약 파일 읽기 실패: {exc}")
            data = {}
        if isinstance(data, dict) and data.get("state"):
            out["state"] = str(data.get("state"))[:20]
            for key in ("checked_at", "generated_at", "note", "masked_account", "key_state", "error"):
                if data.get(key):
                    out[key] = str(data.get(key))[:200]
            if data.get("read_only") is not None:
                out["read_only"] = bool(data.get("read_only"))
            if data.get("order_capable") is not None:
                out["order_capable"] = bool(data.get("order_capable"))
            for key in ("holdings_count", "pnl_pct", "deposit_ok"):
                if data.get(key) is not None:
                    out[key] = data[key]
            if data.get("holdings"):
                out["holdings"] = [
                    {"name": str(h.get("name") or "")[:40], "code": clean_code(h.get("code")),
                     "qty": to_float(h.get("qty")), "pnl_pct": to_float(h.get("pnl_pct"))}
                    for h in data["holdings"][:12] if isinstance(h, dict)
                ]
            if publish:
                for key in ("value", "pnl", "deposit", "orderable"):
                    if data.get(key) is not None:
                        out[key] = data[key]
            else:
                out["masked_amounts"] = True
    return out


def collect_stocks() -> None:
    """config/portfolio.json 의 기록 + 네이버 금융 시세 → data/stocks.json."""
    cfg = read_portfolio()
    virtual = cfg.get("virtual") or {}
    slots = to_int(virtual.get("slots") or 7)
    positions_raw = virtual.get("positions") or []
    trades_raw = virtual.get("trades") or []
    watch_raw = [w for w in (cfg.get("watchlist") or []) if isinstance(w, dict)]

    codes, seen = [], set()
    for item in list(positions_raw) + watch_raw:
        if not isinstance(item, dict):
            continue
        code = clean_code(item.get("code"))
        if code and code not in seen:
            seen.add(code)
            codes.append((code, str(item.get("name") or "")))
    if len(codes) > 30:
        codes = codes[:30]

    quotes, failed = {}, []
    for code, name in codes:
        try:
            quotes[code] = naver_stock(code, name)
        except Exception as exc:  # noqa: BLE001
            log(f"  {code} {name} 시세 건너뜀: {exc}")
            failed.append(f"{name or code}({type(exc).__name__})")

    if not quotes:
        note("stocks", "skipped", "시세를 하나도 받지 못해 기존 파일 유지")
        return

    # 종목 시세에도 지수와 같은 시장 상태·유효시간 판정을 붙인다(확정 종가 전 값 구분).
    from market_semantics import classify
    now = dt.datetime.now(KST)
    session = krx_session(now)
    for q in quotes.values():
        probe = dict(q)
        probe["value"] = q.get("price")
        state = classify(probe, now=now, session=session)
        q.update(state)
        q["generated_at"] = now.isoformat(timespec="seconds")

    virtual_block = build_positions(positions_raw, quotes, slots)
    virtual_block["label"] = str(virtual.get("label") or "가상매매(모의) 계좌")[:40]
    virtual_block["realized"] = build_realized(trades_raw)

    watch_rows = []
    for item in watch_raw:
        code = clean_code(item.get("code"))
        q = quotes.get(code)
        if q:
            watch_rows.append({k: q[k] for k in ("code", "name", "market", "price", "change",
                                                 "change_pct", "dir", "volume", "traded_at", "history",
                                                 "date", "status", "stale", "publishable", "stale_note",
                                                 "valid_until", "quote_at", "observed_at", "source_status",
                                                 "fetch_state")})

    market = read_json("market.json", {}) or {}
    index_keys = ("id", "name", "value", "change", "change_pct", "dir", "date", "status", "stale",
                  "publishable", "stale_note", "valid_until", "quote_at", "observed_at",
                  "source_status", "fetch_state", "generated_at")
    indices = [{k: i.get(k) for k in index_keys}
               for i in (market.get("indices") or []) if i.get("value")]

    account = kiwoom_account(cfg.get("account") or {})
    as_of_quotes = max((str(q.get("date") or q.get("traded_at") or "") for q in quotes.values()))[:10] or None

    payload = {
        "as_of": as_of_quotes,
        "mode": "live",
        "generated_at": now.isoformat(timespec="seconds"),
        "fetched_at": now.isoformat(timespec="seconds"),
        "source": "네이버 금융(한국거래소 시세) · 키움 REST API(선택)",
        "krx_session": session,
        "indices": indices,
        "quotes": sorted(quotes.values(), key=lambda q: q["code"]),
        "watchlist": watch_rows,
        "virtual": virtual_block,
        "account": account,
        "missing": failed,
        "note": "가상매매는 config/portfolio.json 에 적은 모의 기록을 현재가로 평가한 값입니다. 실계좌·수익률은 투자 권유가 아니며, 계좌번호·API 키는 저장소에 남기지 않습니다.",
    }
    write_json("stocks.json", payload)

    v = virtual_block
    note("stocks", "ok", f"시세 {len(quotes)}종목 · 보유 {v['used']}/{slots} · 실현손익 {v['realized']['count']}건"
         + (f" · 미수신 {','.join(failed)}" if failed else ""))


OIL_CADENCE = {"DCOILWTICO": "daily", "DCOILBRENTEU": "daily", "POILDUBUSDM": "monthly"}


def fred_series(series: str, name: str, unit: str) -> dict:
    raw = get_text(FRED.format(series=series))
    cadence = OIL_CADENCE.get(series, "daily")
    rows = []
    for line in raw.splitlines()[1:]:
        parts = line.split(",")
        if len(parts) < 2:
            continue
        val = parse_number(parts[1])  # FRED 결측값 '.' 을 0으로 바꾸지 않고 건너뜁니다
        if val is None:
            continue
        rows.append({"date": parts[0].strip(), "close": round(val, 2)})
    if not rows:
        raise ValueError("값이 없습니다")
    rows = rows[-40:]
    latest = rows[-1]
    prev = rows[-2] if len(rows) > 1 else latest
    change = latest["close"] - prev["close"]
    pct = (change / prev["close"] * 100) if prev["close"] else 0.0
    return {
        "id": series,
        "name": name,
        "value": latest["close"],
        "unit": unit,
        "change": round(change, 2),
        "change_pct": round(pct, 2),
        "dir": "up" if change > 0 else "down" if change < 0 else "flat",
        "date": latest["date"],
        "cadence": cadence,
        "basis_period": latest["date"][:7] if cadence == "monthly" else latest["date"],
        "observed_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "fetch_state": "ok",
        "history": rows[-20:],
        "source": "FRED(세인트루이스 연준)",
        "source_url": f"https://fred.stlouisfed.org/series/{series}",
    }


def opinet_fuel() -> list[dict]:
    """오피넷 오픈API 전국 평균가. OPINET_KEY 가 없으면 건너뛴다(별도 키 필요)."""
    key = OPINET_KEY
    if not key:
        raise ValueError("OPINET_KEY 없음 — 대체 수집으로 즉시 전환")
    payload = get_json(f"{OPINET}?out=json&code={urllib.parse.quote(key)}", timeout=5, retries=1)
    rows = ((payload.get("RESULT") or {}).get("OIL") or [])
    observed_at = dt.datetime.now(KST).isoformat(timespec="seconds")
    out = []
    for code, label in FUEL_CODES:
        for row in rows:
            if str(row.get("PRODCD", "")).strip() != code:
                continue
            price = parse_number(row.get("PRICE"))
            if price is None or price <= 0:
                continue
            diff = parse_number(row.get("DIFF")) or 0.0
            trade = norm_date(row.get("TRADE_DT"))
            # 기준일을 못 읽으면 오늘 날짜로 지어내지 않는다(기준일 누락 → 콘텐츠 제외)
            basis_date = f"{trade[:4]}-{trade[4:6]}-{trade[6:]}" if len(trade) == 8 else None
            out.append({
                "id": code,
                "code": code,
                "name": label,
                "value": round(price, 2),
                "unit": "원/L",
                "change": round(diff, 2),
                "dir": "up" if diff > 0 else "down" if diff < 0 else "flat",
                "date": basis_date,
                "observed_at": observed_at,
                "fetch_state": "ok",
                "source": "오피넷(한국석유공사)",
                "source_url": "https://www.opinet.co.kr",
            })
    if not out:
        raise ValueError("응답에 휘발유·경유 평균가가 없습니다")
    return out


def market_summary(indices: list[dict], oils: list[dict], fuel: list[dict]) -> tuple[str, str]:
    """한 줄 요약과 톤(급락/급등/혼조). 시장 상태를 통과한 값만 '종가·장중'으로 적는다."""
    state_label = {"OPEN": "장중", "CLOSE": "종가", "PRE_OPEN": "개장 전 직전 종가", "HOLIDAY": "휴장일 직전 종가"}
    bits = []
    for it in indices:
        if it.get("publishable") and it.get("status") in state_label:
            bits.append(f"{it['name']} {it['value']:,.2f} {state_label[it['status']]} ({it['change_pct']:+.2f}%)")
        else:
            bits.append(f"{it['name']} 시세 확인 불가")
    if oils:
        oil = oils[0]
        bits.append(f"{oil['name']} {oil['value']:,.2f}달러 ({oil['change_pct']:+.2f}%)")
    if fuel:
        bits.append(f"전국 {fuel[0]['name']} {fuel[0]['value']:,.1f}원")
    first = indices[0] if indices else None
    pct = first["change_pct"] if (first and first.get("publishable") and first.get("change_pct") is not None) else 0
    tone = "급락" if pct <= -2 else "급등" if pct >= 2 else "혼조"
    return " · ".join(bits), tone


def collect_market() -> None:
    current = read_json("market.json", {}) or {}
    prev_index = {i.get("id"): i for i in (current.get("indices") or [])}
    prev_oil = {o.get("id"): o for o in (current.get("oils") or [])}
    prev_fuel = {f.get("id"): f for f in (current.get("fuel") or [])}
    missing = []
    now = dt.datetime.now(KST)
    now_iso = now.isoformat(timespec="seconds")

    indices, oils, fuel = [], [], []
    for code, name in INDICES:
        try:
            indices.append(naver_index(code, name))
        except Exception as exc:  # noqa: BLE001
            log(f"  {name} 건너뜀: {exc}")
            missing.append(f"{name}({type(exc).__name__})")
            if code in prev_index:
                # 이전 값 재사용 — 정상 수집처럼 보이지 않게 fetch_state/상태를 명시한다.
                carried = dict(prev_index[code])
                carried.update({"fetch_state": "fallback", "status": "STALE", "stale": True,
                                "publishable": False, "valid_until": None,
                                "stale_note": "원본 시세 수집 실패 — 이전 값 재사용",
                                "fallback_at": now_iso})
                indices.append(carried)
    for series, name, unit in OILS:
        try:
            oils.append(fred_series(series, name, unit))
        except Exception as exc:  # noqa: BLE001
            log(f"  {name} 건너뜀: {exc}")
            missing.append(f"{name}({type(exc).__name__})")
            if series in prev_oil:
                carried = dict(prev_oil[series])
                carried.update({"fetch_state": "fallback", "stale": True,
                                "stale_note": "원본 통계 수집 실패 — 이전 값 재사용",
                                "fallback_at": now_iso})
                oils.append(carried)
    try:
        fuel = opinet_fuel()
        note("market_fuel", "ok", f"{len(fuel)}개 유종")
    except Exception as exc:  # noqa: BLE001
        log(f"  오피넷 유가 건너뜀: {exc} — 공개 시세 대체 수집 시도")
        try:
            from _extra_collect import fetch_fuel_fallback
            fallback = fetch_fuel_fallback()
            if fallback:
                fuel = fallback
                note("market_fuel", "ok", f"{len(fuel)}개 유종 (대체 수집 · 기준일 미제공)")
            else:
                fuel = list(prev_fuel.values())
                note("market_fuel", "skipped", str(exc)[:120])
        except Exception:
            fuel = list(prev_fuel.values())
            note("market_fuel", "skipped", str(exc)[:120])
    for f0 in fuel:
        if f0.get("fetch_state") != "ok":
            f0.setdefault("fetch_state", "fallback")
            f0.setdefault("stale", True)
            f0.setdefault("stale_note", "대체 수집값 — 기준일 미제공")

    # 암호화폐 및 글로벌 지수 추가 수집
    crypto = []
    global_indices = []
    try:
        from _extra_collect import fetch_crypto, fetch_global_indices
        crypto = fetch_crypto()
        global_indices = fetch_global_indices()
    except Exception as exc:  # noqa: BLE001
        log(f"  암호화폐/글로벌 지수 수집 예외: {exc}")

    # 닷 검토 패키지 — 거래소 세션 + 원본 상태로 지수 항목의 상태를 확정한다.
    # 판정 시각(now)은 수집이 끝난 뒤 현재 시각이어야 한다(observed_at 보다 늦어야 함).
    from market_semantics import classify
    now = dt.datetime.now(KST)
    now_iso = now.isoformat(timespec="seconds")
    session = krx_session(now)
    for idx in indices:
        idx.update(classify(idx, now=now, session=session))
        idx["generated_at"] = now_iso

    fresh = [i for i in indices if i.get("id") in {c for c, _ in INDICES} and i.get("date")]
    if not fresh and not oils:
        note("market", "skipped", "시세를 하나도 받지 못해 기존 파일 유지")
        return

    summary, tone = market_summary(indices, oils, fuel)
    quote_dates = [i.get("date") for i in indices if i.get("fetch_state") == "ok" and i.get("date")]
    write_json("market.json", {
        "as_of": max(quote_dates) if quote_dates else "",
        "mode": "live",
        "generated_at": now_iso,
        "fetched_at": now_iso,
        "krx_session": session,
        "summary": summary,
        "tone": tone,
        "indices": indices,
        "global_indices": global_indices,
        "crypto": crypto,
        "oils": oils,
        "fuel": fuel,
        "missing": missing,
        "note": "코스피·코스닥은 네이버 금융, 국제유가는 FRED(EIA·OPEC 원자료), 국내 유가는 공시/평균가, 암호화폐는 업비트 기준입니다. 투자 권유가 아닙니다.",
    })
    note("market", "ok", f"지수 {len(indices)} · 유가 {len(oils)} · 유종 {len(fuel)}" +
         (f" · 미수신 {','.join(missing)}" if missing else ""))


def collect_news() -> None:
    try:
        from _extra_collect import fetch_news
        articles = fetch_news()
        write_json("news.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
            "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
            "items": articles,
            "count": len(articles),
            "source": "Google 뉴스 경제/주요 RSS"
        })
        note("news", "ok", f"기사 {len(articles)}개")
    except Exception as exc:
        log(f"  뉴스 수집 건너뜀: {exc}")
        note("news", "skipped", str(exc)[:120])


# --------------------------------------------------------------------------
# 10. 오늘의 숫자 — 수집값에서 후보 생성(쇼츠 훅·블로그 소재 포함)
# --------------------------------------------------------------------------

def collect_numbers() -> None:
    """오늘의 숫자 생성. 닷 검토 패키지(market_semantics)로 지수를 다시 판정하고,
    모든 항목에 기준일·기준기간·관측시각·생성시각·수집상태를 분리해 남긴다.
    기준일이 없거나 이전 값을 재사용한 항목은 문구를 지어내지 않고 stale 로 표시한다."""
    from market_semantics import classify, render_index

    macro = read_json("macro.json", {}) or {}
    rates = read_json("rates.json", {}) or {}
    applyhome = read_json("applyhome.json", {}) or {}
    trade = read_json("trade.json", {}) or {}
    realestate = read_json("realestate.json", {}) or {}
    bids = read_json("bids.json", {}) or {}
    fieldday = read_json("fieldday.json", {}) or {}
    market = read_json("market.json", {}) or {}

    now = dt.datetime.now(KST)
    generated_at = now.isoformat(timespec="seconds")
    today = now.date()
    session = krx_session(now)
    items: list[dict] = []

    def run_state_of(dataset: str) -> tuple[str, str]:
        """(fetch_state, observed_at) — 이번 실행에서 그 데이터를 실제로 수집한 시각."""
        for s in STATE:
            if s["dataset"] == dataset:
                if s["state"] == "ok":
                    return "ok", str(s.get("at") or "")
                return "fallback", ""
        return "fallback", ""

    def safe_date(text) -> str:
        t = str(text or "").strip()[:10]
        try:
            return dt.date.fromisoformat(t).isoformat() if len(t) == 10 else ""
        except ValueError:
            return ""

    def add(tag, figure, hook, interpret, source, url, dataset, basis,
            *, observed_at="", cadence="", basis_period="",
            short="", blog_title="", blog_summary="", series=None,
            stale=False, stale_note=""):
        fetch_state, run_at = run_state_of(dataset)
        basis_date = safe_date(basis)
        entry = {
            "id": f"n{len(items) + 1:02d}",
            "tag": tag,
            "figure": figure,
            "hook": hook,
            "interpret": interpret,
            "source": source,
            "source_url": url,
            "dataset": dataset,
            "basis_date": basis_date,
            "basis_period": basis_period,
            "cadence": cadence,
            "observed_at": observed_at or run_at,
            "generated_at": generated_at,
            "fetch_state": fetch_state,
            # 빈 문구를 기본값으로 자동 대체하지 않는다(사용 금지 항목이 다시 살아나지 않도록).
            "short_hook": short,
            "blog_title": blog_title,
            "blog_summary": blog_summary,
        }
        points = []
        for v in (series or []):
            num = parse_number(v)
            if num is not None:
                points.append(round(num, 2))
        if len(points) > 2:
            entry["series"] = points[-14:]
        reason = ""
        if not basis_date:
            reason = "기준일 누락"
        elif fetch_state != "ok":
            reason = "이번 수집 실패·이전 값 재사용"
        if stale:
            reason = stale_note or reason or "갱신 지연"
        if reason:
            entry["stale"] = True
            entry["stale_note"] = reason
        items.append(entry)

    base = None
    for m in macro.get("items", []):
        if m.get("id") == "base_rate":
            base = parse_number(m.get("value"))

    # --- 증시: 지수 2개 — 닷 검토 패키지 classify/render_index ----------------
    for idx in (market.get("indices") or [])[:2]:
        state = classify(idx, now=now, session=session)
        content = render_index(idx, state)
        entry = {
            "id": f"n{len(items) + 1:02d}",
            "tag": "증시",
            "dataset": "market",
            "source": idx.get("source") or "네이버 금융",
            "source_url": idx.get("source_url") or "",
            "generated_at": generated_at,
            "fetch_state": idx.get("fetch_state") or "fallback",
        }
        entry.update(content)
        entry["id"] = f"n{len(items) + 1:02d}"
        items.append(entry)

    # --- 국제유가: 일간(WTI·브렌트) / 월간(두바이) 구분 -------------------------
    oils = market.get("oils") or []
    if oils:
        oil = oils[0]
        odate = safe_date(oil.get("date"))
        cadence = str(oil.get("cadence") or ("monthly" if oil.get("id") == "POILDUBUSDM" else "daily"))
        period = str(oil.get("basis_period") or (odate[:7] if odate else ""))
        ov = parse_number(oil.get("value"))
        opct = parse_number(oil.get("change_pct"))
        if ov is not None and opct is not None:
            move = "올랐습니다" if opct > 0 else "내렸습니다" if opct < 0 else "변동이 없었습니다"
            if cadence == "monthly" and len(period) == 7:
                basis_txt = f"{period[:4]}년 {period[5:7]}월 월간"
                cmp_txt = "전월 대비"
            else:
                basis_txt = f"{odate} 기준" if odate else "기준일 미확인"
                cmp_txt = "전일 대비"
            name_txt = oil.get("name") or "WTI"
            add("유가", f"{ov:,.2f}달러", f"{name_txt} 배럴당",
                f"{basis_txt}입니다. {cmp_txt} {opct:+.2f}% {move}. "
                "국제유가는 국내 주유소 가격·물가와 함께 보는 지표입니다.",
                oil.get("source") or "FRED", oil.get("source_url") or "", "market", odate,
                observed_at=str(oil.get("observed_at") or ""), cadence=cadence, basis_period=period,
                stale=(oil.get("fetch_state") != "ok"),
                stale_note=(oil.get("stale_note") or "이전 값 재사용"),
                short=f"{name_txt} {ov:,.2f}달러 ({basis_txt}) — {cmp_txt} {abs(opct):.2f}% {move}.",
                blog_title=f"{name_txt} {ov:,.2f}달러 ({basis_txt}), {cmp_txt} {opct:+.2f}%",
                blog_summary=f"{basis_txt} {name_txt}가 배럴당 {ov:,.2f}달러를 기록했습니다. {cmp_txt} {opct:+.2f}% {move}.",
                series=[h.get("close") for h in (oil.get("history") or [])])

    # --- 국내 유가: 대체 수집값은 기준일이 없으면 콘텐츠 사용 금지 ---------------
    for f0 in (market.get("fuel") or [])[:1]:
        fv = parse_number(f0.get("value"))
        if fv is None:
            continue
        fchg = parse_number(f0.get("change"))
        fdate = safe_date(f0.get("date"))
        fname = f0.get("name") or "휘발유"
        if fdate and fchg is not None:
            move = "올랐습니다" if fchg > 0 else "내렸습니다" if fchg < 0 else "변동이 없었습니다"
            add("유가", f"{fv:,.1f}원", f"전국 {fname} 평균가",
                f"{fdate} 기준 전국 평균입니다. 전일 대비 {abs(fchg):,.1f}원 {move}. "
                f"주유 50L 기준으로 환산하면 {fv * 50:,.0f}원입니다.",
                f0.get("source") or "오피넷", f0.get("source_url") or "", "market", fdate,
                observed_at=str(f0.get("observed_at") or ""), cadence="daily", basis_period=fdate,
                short=f"전국 {fname} {fv:,.1f}원 ({fdate} 기준) — 전일 대비 {abs(fchg):,.1f}원 {move}.",
                blog_title=f"전국 {fname} {fv:,.1f}원, 기준일 {fdate}",
                blog_summary=f"{fdate} 기준 전국 주유소 {fname} 평균가는 리터당 {fv:,.1f}원입니다. "
                             f"전일 대비 {abs(fchg):,.1f}원 {move}.")
        else:
            # 기준일이 제공되지 않는 대체 수집값 — 문구는 만들되 대본 사용은 막는다.
            add("유가", f"{fv:,.1f}원", "전국 휘발유 평균가 (기준일 미확인)",
                "대체 수집값이라 기준일이 없습니다. 최신 확인 전에는 대본에 쓰지 않습니다.",
                f0.get("source") or "네이버 금융", f0.get("source_url") or "", "market", "",
                observed_at=str(f0.get("observed_at") or ""), cadence="daily", basis_period="",
                stale=True, stale_note="대체 수집값 기준일 누락")

    # --- 거시: 금리·물가·환율 — 통계 대상 기간을 기준일로 ----------------------
    for m in macro.get("items", []):
        if m["id"] == "base_rate":
            period = str(m.get("period") or "")
            basis = f"{period}-01" if re.fullmatch(r"\d{4}-\d{2}", period) else ""
            period_txt = f"{period[:4]}년 {period[5:7]}월" if basis else "기준 기간 미확인"
            chg = str(m.get("change", ""))
            chg_txt = f"{chg}%p" if chg.startswith("-") else f"+{chg}%p" if chg else "변동 없음"
            add("금리", f"연 {m['value']}%", "기준금리",
                f"{period_txt} 기준 한국은행 기준금리입니다. {m.get('change_note', '')} {chg_txt}.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", basis,
                cadence="monthly", basis_period=period,
                short=f"기준금리 연 {m['value']}% ({period_txt} 기준) — 전월 대비 {chg_txt}.",
                blog_title=f"기준금리 연 {m['value']}% ({period_txt}), 예금·대출 금리 기준선",
                blog_summary=f"{period_txt} 한국은행 기준금리가 연 {m['value']}%입니다. 전월 대비 {chg_txt}.",
                series=[h.get("value") for h in (m.get("history") or [])])
        if m["id"] == "cpi":
            period = str(m.get("period") or "")
            basis = f"{period}-01" if re.fullmatch(r"\d{4}-\d{2}", period) else ""
            period_txt = f"{period[:4]}년 {period[5:7]}월" if basis else "기준 기간 미확인"
            add("물가", f"{m['value']}%", "소비자물가 상승률",
                f"{period_txt} 기준 전년동월 대비 {m['value']}%입니다.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", basis,
                cadence="monthly", basis_period=period,
                short=f"물가 상승률 {m['value']}% ({period_txt} 기준, 전년동월 대비).",
                blog_title=f"물가 상승률 {m['value']}% ({period_txt}), 체감 물가는 왜 더 높을까",
                blog_summary=f"{period_txt} 소비자물가가 전년동월 대비 {m['value']}% 올랐습니다. "
                             "밥상 물가·외식 물가는 전체 지수와 다르게 움직일 수 있습니다.",
                series=[h.get("value") for h in (m.get("history") or [])])
        if m["id"] == "usdkrw":
            fx_date = safe_date(m.get("date") or "")
            add("환율", f"{m['value']}원", "원/달러 환율",
                f"{fx_date or '기준일 미확인'} 매매기준율 기준입니다. 전일 대비 {m.get('change', '')}원. "
                "환율은 수입 물가와 함께 보는 지표입니다.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", fx_date,
                cadence="daily", basis_period=fx_date,
                short=f"원/달러 {m['value']}원 ({fx_date or '기준일 미확인'} 매매기준율) — 전일 대비 {m.get('change', '')}원.",
                blog_title=f"원/달러 {m['value']}원 ({fx_date or '기준일 미확인'}), 환율 읽는 법",
                blog_summary=f"{fx_date or '기준일 미확인'} 매매기준율 원/달러 환율은 {m['value']}원입니다. 전일 대비 {m.get('change', '')}원.",
                series=[h.get("value") for h in (m.get("history") or [])])

    # --- 금리: 예금·대출 -----------------------------------------------------
    deposits = [p for p in rates.get("products", []) if p["type"] == "정기예금"]
    loans = [p for p in rates.get("products", []) if p["type"] == "주택담보대출"]
    best = max(deposits, key=lambda p: p["rate_max"]) if deposits else None
    if best:
        term_txt = str(best.get("term") or "해당 기간")
        gap_txt = ""
        if base is not None:
            gap_txt = f" 기준금리보다 {best['rate_max'] - base:+.2f}%p 높은 수준입니다."
        add("금리", f"연 {best['rate_max']:.2f}%", f"{best['bank']} {term_txt} 정기예금 최고금리",
            f"{term_txt} 기준 최고금리입니다. 우대조건을 채워야 적용되는 경우가 많습니다.{gap_txt}",
            "금융감독원 금융상품한눈에", "https://finlife.fss.or.kr", "rates", rates.get("as_of"),
            cadence="daily", basis_period=str(rates.get("as_of") or ""),
            short=f"{best['bank']} {term_txt} 정기예금 최고 연 {best['rate_max']:.2f}% — 우대조건은 상품별로 확인해야 합니다.",
            blog_title=f"{best['term']} 정기예금 최고 연 {best['rate_max']:.2f}%, 가입 전 우대조건부터",
            blog_summary=f"{best['bank']}의 {term_txt} 정기예금 최고금리는 연 {best['rate_max']:.2f}%입니다. "
                         "최고금리는 우대조건을 채워야 적용되므로 기본금리와 조건을 함께 봐야 합니다.")
    if loans and best:
        low = min(loans, key=lambda p: p["rate_min"])
        if low["rate_min"] < best["rate_max"]:
            add("금리", f"{low['rate_min']:.2f}%", "주택담보대출 최저금리",
                f"{best['term']} 예금 최고 {best['rate_max']:.2f}%보다 낮습니다. 대출·예금 금리가 역전된 구간입니다.",
                "금융감독원 금융상품한눈에", "https://finlife.fss.or.kr", "rates", rates.get("as_of"),
                cadence="daily", basis_period=str(rates.get("as_of") or ""),
                short=f"주담대 최저 {low['rate_min']:.2f}% vs 예금 최고 {best['rate_max']:.2f}% — 금리가 역전됐습니다.",
                blog_title=f"대출 {low['rate_min']:.2f}%가 예금 {best['rate_max']:.2f}%보다 싸다, 무슨 뜻인가",
                blog_summary=f"주택담보대출 최저금리가 연 {low['rate_min']:.2f}%로, 정기예금 최고금리 연 {best['rate_max']:.2f}%보다 낮습니다. "
                             "빌린 돈의 금리가 맡긴 돈의 금리보다 낮은 구간입니다.")

    # --- 청약: 생성 시점의 접수 상태(예정·중·종료) 확인 ----------------------
    applies = [a for a in applyhome.get("items", [])
               if safe_date(a.get("apply_start")) and safe_date(a.get("apply_end"))]
    active = [a for a in applies if safe_date(a.get("apply_end")) >= today.isoformat()]
    if active:
        active.sort(key=lambda a: (a["apply_start"], a["apply_end"]))
        nxt = active[0]
        start_d = dt.date.fromisoformat(safe_date(nxt["apply_start"]))
        end_d = dt.date.fromisoformat(safe_date(nxt["apply_end"]))
        st = "접수 예정" if today < start_d else "접수 중" if today <= end_d else "종료"
        period_txt = f"{nxt['apply_start']} ~ {nxt['apply_end']}"
        add("청약", f"{to_int(nxt.get('units')):,}세대", f"{nxt['name']} · {st}",
            f"{st} — 접수 기간 {period_txt}. {nxt.get('region', '')} {nxt.get('type', '')} 공고입니다. "
            "접수 기간·자격은 청약홈 원문에서 다시 확인하세요.",
            "한국부동산원 청약홈", "https://www.applyhome.co.kr", "applyhome", nxt["apply_start"],
            cadence="event", basis_period=period_txt,
            short=f"{nxt['name']}, {to_int(nxt.get('units')):,}세대 — {st} ({period_txt}).",
            blog_title=f"{nxt['name']} {to_int(nxt.get('units')):,}세대 청약 {st}, 조건부터 따져보자",
            blog_summary=f"{nxt.get('region', '')} {nxt['name']} {to_int(nxt.get('units')):,}세대 청약이 {st}입니다. "
                         f"접수 기간은 {period_txt}이며 원문 공고를 확인하세요.")

    # --- 수출: 기준월 + 조회 품목 범위 명시 -----------------------------------
    months = trade.get("months", [])
    if months:
        last = months[-1]
        month = str(last.get("month") or "")
        basis = f"{month}-01" if re.fullmatch(r"\d{4}-\d{2}", month) else ""
        month_txt = f"{month[:4]}년 {month[5:7]}월" if basis else "기준 월 미확인"
        add("수출", f"{last['semiconductor'] / 100:.1f}억 달러", "월 반도체 수출",
            f"{month_txt} 관세청 수출입 통계 기준입니다. 전년동월비 {last.get('yoy_semiconductor', 0):+.1f}%. "
            "월별 확정치는 이후 개정될 수 있습니다.",
            "관세청", "https://unipass.customs.go.kr", "trade", basis,
            cadence="monthly", basis_period=month,
            short=f"반도체 수출 {last['semiconductor'] / 100:.1f}억 달러 ({month_txt}) — 전년동월비 {last.get('yoy_semiconductor', 0):+.1f}%.",
            blog_title=f"반도체 수출 {last['semiconductor'] / 100:.1f}억 달러 ({month_txt}), {last.get('yoy_semiconductor', 0):+.1f}%의 의미",
            blog_summary=f"{month_txt} 반도체 수출이 {last['semiconductor'] / 100:.1f}억 달러를 기록했습니다. "
                         f"전년동월비 {last.get('yoy_semiconductor', 0):+.1f}%. 관세청 월간 수출입 통계 기준입니다.",
            series=[mm.get("semiconductor") for mm in months])
        if trade.get("items"):
            top = max(trade["items"], key=lambda x: x.get("share") or 0)
            names = "·".join(str(x.get("name")) for x in trade["items"])
            n_items = len(trade["items"])
            add("수출", f"{top['share']:.1f}%", f"조회 품목 중 {top['name']} 비중",
                f"관세청에서 조회한 {n_items}개 품목({names}) 합계 안에서의 비중입니다. 국가 전체 수출 비중이 아닙니다.",
                "관세청", "https://unipass.customs.go.kr", "trade", basis,
                cadence="monthly", basis_period=month,
                short=f"조회 {n_items}개 품목 합계 중 {top['name']} 비중 {top['share']:.1f}% — 전체 수출 비중은 아닙니다.",
                blog_title=f"조회 품목 중 {top['name']} 비중 {top['share']:.1f}% — 전체 수출 구조와 구분해서 보기",
                blog_summary=f"관세청 조회 품목 {n_items}개({names}) 합계 기준으로 {top['name']} 비중은 {top['share']:.1f}%입니다. "
                             "국가 전체 수출 비중이 아니므로 전체 수출 구조로 확대해 읽지 않습니다.")

    # --- 부동산 ---------------------------------------------------------------
    rows = realestate.get("items", [])
    if rows:
        latest = sorted(rows, key=lambda r: r["date"])[-1]
        add("부동산", f"{latest['price'] / 10000:.1f}억원",
            f"{latest['district']} {latest['complex']} 실거래",
            f"전용 {latest['area']}㎡ · {latest['date']} 계약. 실거래 신고는 취소·정정될 수 있으니 원문을 확인하세요.",
            "국토교통부 실거래가", "https://rt.molit.go.kr", "realestate", latest["date"],
            cadence="event", basis_period=latest["date"],
            short=f"{latest['district']} {latest['complex']} 전용 {latest['area']}㎡ — {latest['date']} {latest['price'] / 10000:.1f}억원에 거래.",
            blog_title=f"{latest['district']} {latest['complex']} {latest['price'] / 10000:.1f}억원, 실거래 기준일 {latest['date']}",
            blog_summary=f"{latest['date']} 계약 기준 {latest['district']} {latest['complex']} 전용 {latest['area']}㎡가 "
                         f"{latest['price'] / 10000:.1f}억원에 신고됐습니다. 실거래가는 계약 후 30일 내 신고라 최근 1~2개월은 비어 보일 수 있습니다.")

    # --- 조달: 생성 시점에 마감된 공고는 제외 ---------------------------------
    if bids.get("items"):
        open_bids = []
        for b in bids["items"]:
            close_raw = str(b.get("close") or "")
            try:
                close_dt = dt.datetime.strptime(close_raw[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
            except ValueError:
                continue
            if close_dt > now:
                open_bids.append(b)
        if open_bids:
            top = max(open_bids, key=lambda b: b.get("price") or 0)
            add("조달", f"{top['price'] / 100000000:.0f}억원", top["title"],
                f"{top['org']} 공고, 마감 {top['close']}. 마감 여부는 콘텐츠 사용 시점에 공고 원문에서 다시 확인하세요.",
                "조달청 나라장터", "https://www.g2b.go.kr", "bids", bids.get("as_of"),
                cadence="event", basis_period=f"마감 {top['close']}",
                short=f"{top['org']}, {top['price'] / 100000000:.0f}억원 규모 공고 — 마감 {top['close']}.",
                blog_title=f"{top['price'] / 100000000:.0f}억원 입찰, 누가 가져갈까",
                blog_summary=f"발주처는 {top['org']}, 공고 금액은 {top['price'] / 100000000:.0f}억원, 마감은 {top['close']}입니다. "
                             "금액이 큰 공고일수록 컨소시엄 구성과 실적 요건이 당락을 가릅니다.")

    # --- 골프: 일몰·마지막 홀 티오프·라운딩 종료 기준을 하나로 ---------------
    weather = fieldday.get("weather", {})
    sun = weather.get("sun") or {}
    if sun.get("sunset"):
        wdate = safe_date(weather.get("date"))
        add("골프", sun["sunset"], "일몰 시각",
            f"{wdate or '기준일 미확인'} 기준 일몰 {sun['sunset']}입니다. 라운딩 종료(퍼팅 아웃)는 일몰 전에, "
            "마지막 홀 티오프는 일몰 2시간 전이 안전 기준입니다.",
            "한국천문연구원 일출·일몰", "https://astro.kasi.re.kr", "fieldday", wdate,
            cadence="daily", basis_period=wdate,
            short=f"일몰 {sun['sunset']} — 마지막 홀 티오프는 일몰 2시간 전, 라운딩 종료는 일몰 전에.",
            blog_title=f"일몰 {sun['sunset']}, 라운딩 마지막 티오프 기준",
            blog_summary=f"{wdate or '기준일 미확인'} 일몰은 {sun['sunset']}입니다. "
                         "마지막 홀 티오프는 일몰 2시간 전, 라운딩 종료는 일몰 전이 기준입니다.")

    if len(items) < 4:
        note("numbers", "skipped", f"후보 {len(items)}개 — 최소 4개가 모여야 갱신")
        return
    used = {it["dataset"] for it in items}
    all_live = all((read_json(f"{ds}.json", {}) or {}).get("mode") == "live" for ds in used)
    write_json("numbers.json", {
        "as_of": today_kst().isoformat(),
        "mode": "live" if all_live else "sample",
        "generated_at": generated_at,
        "fetched_at": generated_at,
        "krx_session": session,
        "note": "수집값에서 자동 생성한 대본 후보입니다. 카드마다 쇼츠 훅 1줄과 블로그 제목·요약이 붙고, 기준일 누락·갱신 지연·유효시간 만료 항목은 대본에서 제외됩니다.",
        "items": items,
    })
    excluded = sum(1 for it in items if it.get("stale"))
    note("numbers", "ok", f"{len(items)}개 후보 · 사용 가능 {len(items) - excluded}개 · 제외 {excluded}개")


# --------------------------------------------------------------------------
# meta.json — 키·데이터 상태
# --------------------------------------------------------------------------

DATASET_META = {
    "macro": ("data/macro.json", "거시지표", "ECOS"),
    "rates": ("data/rates.json", "금리 비교", "금융상품한눈에"),
    "market": ("data/market.json", "시장·유가·가상자산", "네이버 금융 · FRED · 오피넷 · 업비트"),
    "stocks": ("data/stocks.json", "주식·가상매매·실계좌", "네이버 금융 · 키움 브리지(선택)"),
    "news": ("data/news.json", "실시간 주요 뉴스", "Google 뉴스"),
    "realestate": ("data/realestate.json", "아파트 실거래", "국토교통부"),
    "applyhome": ("data/applyhome.json", "청약 일정", "청약홈"),
    "holidays": ("data/holidays.json", "공휴일", "천문연 특일정보"),
    "trade": ("data/trade.json", "수출입 동향", "관세청"),
    "bids": ("data/bids.json", "나라장터 입찰", "나라장터"),
    "numbers": ("data/numbers.json", "오늘의 숫자", "위 데이터 가공"),
    "fieldday": ("data/fieldday.json", "필드데이", "기상청·에어코리아·TourAPI·천문연"),
}

COUNT_KEY = {
    "macro": "items", "rates": "products", "realestate": "items", "applyhome": "items",
    "holidays": "items", "trade": "items", "bids": "items", "numbers": "items",
    "market": "indices", "stocks": "quotes",
}


def update_meta() -> None:
    current = read_json("meta.json", {}) or {}
    now_iso = dt.datetime.now(KST).isoformat(timespec="seconds")
    kiwoom_state, kiwoom_note = "missing", ""
    if Path(KIWOOM_SUMMARY_FILE).is_file():
        try:
            kj = json.loads(Path(KIWOOM_SUMMARY_FILE).read_text(encoding="utf-8"))
            st = str(kj.get("state") or "")
            kiwoom_state = "ok" if st == "linked" else "delayed" if st == "delayed" else "error"
            kiwoom_note = str(kj.get("note") or "")[:160]
        except (OSError, ValueError):
            kiwoom_state = "error"
    keys = [
        {"id": "DATA_GO_KR_KEY", "name": "공공데이터포털 일반 인증키",
         "state": "ok" if DATA_KEY else "missing",
         "covers": "기상청 단기예보·초단기실황, 기상특보, 에어코리아, TourAPI, 국토부 실거래가, 나라장터, 관세청, 특일·일출일몰, 청약홈(odcloud)"},
        {"id": "FINLIFE_KEY", "name": "금융상품한눈에 auth 키",
         "state": "ok" if FINLIFE_KEY else "missing",
         "covers": "정기예금·적금·주택담보대출·개인신용대출 금리"},
        {"id": "ECOS_KEY", "name": "한국은행 ECOS 인증키",
         "state": "ok" if ECOS_KEY else "missing",
         "covers": "기준금리·소비자물가·원/달러"},
        {"id": "OPINET_KEY", "name": "오피넷 오픈API 키(선택)",
         "state": "ok" if OPINET_KEY else "missing", "optional": True,
         "covers": "전국 휘발유·경유 평균가 — 없으면 국내 유가만 건너뜁니다"},
        {"id": "KIWOOM_BRIDGE", "name": "키움 실계좌 브리지(선택 · 서버 전용)",
         "state": kiwoom_state, "optional": True,
         "covers": "키움 실계좌 요약(보유 종목 수·수익률, 금액은 설정 시) — 없으면 「미연동」으로 표시",
         "note": kiwoom_note},
    ]

    run_by_ds = {s["dataset"]: s for s in STATE}
    old_last_ok = {}
    for row in (current.get("datasets") or []):
        old_last_ok[row.get("id")] = row.get("last_ok_at") or ""

    datasets = []
    live = 0
    for ds, (path, label, source) in DATASET_META.items():
        payload = read_json(path.split("/")[-1], {}) or {}
        count = len(payload.get(COUNT_KEY.get(ds, "items"), []) or [])
        if ds == "fieldday":
            count = len(payload.get("courses", []) or [])

        state = "live" if payload.get("mode") == "live" else "sample"
        run = run_by_ds.get(ds) or {}
        run_state = run.get("state", "kept")
        if run_state == "error":
            state = "error"
        if state == "live":
            live += 1
        elif state == "sample" and run_state == "error":
            state = "error"

        last_ok = now_iso if run_state == "ok" else old_last_ok.get(ds, "")
        as_of = payload.get("as_of") or (payload.get("weather") or {}).get("date") or ""
        entry = {"id": ds, "file": path, "label": label, "source": source,
                 "state": state, "as_of": str(as_of)[:10], "items": count,
                 "run_state": run_state, "last_ok_at": last_ok}
        if run_state == "error":
            # 이번 수집은 실패 — 데이터 파일은 마지막 정상값 그대로 두고(stale) 타임스탬프를 보존한다.
            entry["error"] = (run.get("message") or "")[:160]
            entry["stale"] = True
            entry["last_error_at"] = now_iso
            entry["stale_note"] = f"이번 수집 실패 — 마지막 정상값 유지(기준일 {str(as_of)[:10] or '미상'})"
        datasets.append(entry)

    results = [{"dataset": s["dataset"], "state": s["state"], "message": (s.get("message") or "")[:160]}
               for s in STATE]
    failed = [r for r in results if r["state"] == "error"]
    skipped = [r for r in results if r["state"] == "skipped"]

    new_meta = {
        "app": "생활경제 레이더",
        "mode": "live" if live else "sample",
        "collector_version": COLLECTOR_VERSION,
        "keys": keys,
        "datasets": datasets,
        "generated_at": now_iso,
        "schedule": {"times": ["06:20", "12:20"], "timezone": "Asia/Seoul"},
        "last_run": {
            "at": now_iso,
            "state": "ok" if not failed else "partial",
            "ok": sum(1 for r in results if r["state"] == "ok"),
            "skipped": len(skipped),
            "failed": len(failed),
            "results": results,
        },
    }
    # 생성 시각은 매 실행마다 갱신한다(이전에는 내용이 같으면 파일을 쓰지 않아
    # 화면이 06:20 갱신을 12:20 이후에도 그대로 보여 주는 문제가 있었다).
    write_json("meta.json", new_meta)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> int:
    log(f"생활경제 레이더 수집기 {COLLECTOR_VERSION}")
    log(f"KST {dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M')}")
    log(f"DATA_GO_KR_KEY {'있음' if DATA_KEY else '없음'} · "
        f"FINLIFE_KEY {'있음' if FINLIFE_KEY else '없음'} · "
        f"ECOS_KEY {'있음' if ECOS_KEY else '없음'} · "
        f"OPINET_KEY {'있음' if OPINET_KEY else '없음'} · "
        f"키움 브리지 {'있음' if Path(KIWOOM_SUMMARY_FILE).is_file() else '없음'}")

    if ONLY:
        log(f"--only={ONLY} — 해당 데이터만 갱신합니다.")
        if ONLY in ("stocks", "stock"):
            collect_stocks()
            update_meta()
            ok = sum(1 for s in STATE if s["state"] == "ok")
            log(f"완료 — 성공 {ok}개 / 건너뜀 {sum(1 for s in STATE if s['state'] == 'skipped')}개 / "
                f"오류 {sum(1 for s in STATE if s['state'] == 'error')}개")
            return 0
        log(f"알 수 없는 데이터셋: {ONLY}")
        return 2

    if not (DATA_KEY or FINLIFE_KEY or ECOS_KEY):
        log("공공 API 키가 없습니다 — 키 없이 받을 수 있는 시장 시세만 갱신하고 나머지 데이터는 그대로 둡니다.")

    if DATA_KEY:
        collect_holidays()
        collect_realestate()
        collect_applyhome()
        collect_trade()
        collect_bids()
        collect_fieldday()

    collect_macro()

    if FINLIFE_KEY:
        collect_rates()
    else:
        note("rates", "skipped", "FINLIFE_KEY 없음 — 샘플 유지")

    collect_market()
    collect_stocks()
    collect_news()
    collect_numbers()
    update_meta()

    ok = sum(1 for s in STATE if s["state"] == "ok")
    log(f"완료 — 성공 {ok}개 / 건너뜀 {sum(1 for s in STATE if s['state'] == 'skipped')}개 / "
        f"오류 {sum(1 for s in STATE if s['state'] == 'error')}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
