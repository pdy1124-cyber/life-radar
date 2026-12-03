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
import json
import math
import os
import re
import sys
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

DRY_RUN = "--dry-run" in sys.argv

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
    STATE.append({"dataset": dataset, "state": state, "message": message})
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


def get_json(url: str, timeout: int = 25):
    import re
    status = 200
    req = urllib.request.Request(url, headers={"User-Agent": "life-radar-collector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read().decode("utf-8", "replace")
            status = getattr(res, "status", 200)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        status = exc.code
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
    """XML만 돌려주는 오픈API(예: 관세청 품목별 수출입실적)를 dict 목록으로 바꾼다."""
    import xml.etree.ElementTree as ET

    parts = []
    if key:
        parts.append("serviceKey=" + encode_service_key(key))
    parts.extend(f"{k}={urllib.parse.quote_plus(str(v))}" for k, v in params.items())
    url = base + "?" + "&".join(parts)
    req = urllib.request.Request(url, headers={"User-Agent": "life-radar-collector/1.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        raw = res.read().decode("utf-8", "replace")
    root = ET.fromstring(raw)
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


def collect_macro() -> None:
    if not ECOS_KEY:
        note("macro", "skipped", "ECOS_KEY 없음 — 샘플 유지")
        return
    try:
        rate = ecos_rows("722Y001", "M", "0101000", 6)   # 기준금리(월)
        cpi = ecos_rows("901Y009", "M", "0", 15)          # 소비자물가지수 총지수(월, 2020=100)
        fx = ecos_rows("731Y001", "D", "0000001", 10)     # 원/미국달러 매매기준율(일)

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
                "stat_code": "722Y001 / 0101000",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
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
                "stat_code": "901Y009 / 0",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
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
                "stat_code": "731Y001 / 0000001",
                "source": "한국은행 ECOS",
                "source_url": "https://ecos.bok.or.kr",
            })

        if len(items) < 2:
            raise ValueError("응답 항목이 부족합니다")
        write_json("macro.json", {
            "as_of": today_kst().isoformat(),
            "mode": "live",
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
        payload = api_json(
            ASTRO + "/SpcdeInfoService/getRestDeInfo",
            {"solYear": year, "numOfRows": 100, "pageNo": 1, "_type": "json"},
            DATA_KEY,
        )
        check(payload)
        items = []
        for it in items_of(payload):
            raw = str(it.get("locdate", ""))
            if len(raw) != 8:
                continue
            items.append({
                "date": f"{raw[:4]}-{raw[4:6]}-{raw[6:]}",
                "name": it.get("dateName", ""),
            })
        if not items:
            raise ValueError("공휴일이 없습니다")
        write_json("holidays.json", {
            "year": year,
            "mode": "live",
            "source": "한국천문연구원 특일정보 (SpcdeInfoService.getRestDeInfo)",
            "items": items,
        })
        note("holidays", "ok", f"{len(items)}일")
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
# 9. 오늘의 숫자 — 수집값에서 후보 생성
# --------------------------------------------------------------------------

def collect_numbers() -> None:
    macro = read_json("macro.json", {}) or {}
    rates = read_json("rates.json", {}) or {}
    applyhome = read_json("applyhome.json", {}) or {}
    trade = read_json("trade.json", {}) or {}
    realestate = read_json("realestate.json", {}) or {}
    bids = read_json("bids.json", {}) or {}
    fieldday = read_json("fieldday.json", {}) or {}

    fetched_at = dt.datetime.now(KST).isoformat(timespec="seconds")
    items: list[dict] = []

    def stale_of(dataset: str) -> str:
        for s in STATE:
            if s["dataset"] == dataset and s["state"] == "error":
                return s["message"][:120]
        return ""

    def add(tag, figure, hook, interpret, source, url, dataset, basis):
        entry = {
            "id": f"n{len(items) + 1:02d}",
            "tag": tag,
            "figure": figure,
            "hook": hook,
            "interpret": interpret,
            "source": source,
            "source_url": url,
            "dataset": dataset,
            "basis_date": (basis or today_kst().isoformat())[:10],
            "fetched_at": fetched_at,
        }
        reason = stale_of(dataset)
        if reason:
            entry["stale"] = True
            entry["stale_note"] = reason
        items.append(entry)

    for m in macro.get("items", []):
        if m["id"] == "base_rate":
            chg = str(m.get("change", ""))
            chg_txt = f"{chg}%p" if chg.startswith("-") else f"+{chg}%p" if chg else "변동 없음"
            add("금리", f"연 {m['value']}%", "기준금리",
                f"한국은행 기준금리입니다. {m.get('change_note', '')} {chg_txt}.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", macro.get("as_of"))
        if m["id"] == "cpi":
            add("물가", f"{m['value']}%", "소비자물가 상승률",
                f"전년동월 대비 {m['value']}%입니다. 물가가 2%대면 금리 인하 여지가 남습니다.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", macro.get("as_of"))
        if m["id"] == "usdkrw":
            add("환율", f"{m['value']}원", "원/달러 환율",
                f"전일 대비 {m.get('change', '')}원입니다. 환율은 3개월 뒤 수입 물가로 전이되니 물가·기준금리와 함께 보세요.",
                "한국은행 ECOS", "https://ecos.bok.or.kr", "macro", macro.get("as_of"))

    deposits = [p for p in rates.get("products", []) if p["type"] == "정기예금"]
    loans = [p for p in rates.get("products", []) if p["type"] == "주택담보대출"]
    best = max(deposits, key=lambda p: p["rate_max"]) if deposits else None
    if best:
        add("금리", f"연 {best['rate_max']:.2f}%", f"{best['bank']} {best['term']} 정기예금 최고금리",
            "기준금리와의 격차가 벌어질수록 갈아타기 효익이 커집니다. 우대조건을 확인하세요.",
            "금융감독원 금융상품한눈에", "https://finlife.fss.or.kr", "rates", rates.get("as_of"))
    if loans and best:
        low = min(loans, key=lambda p: p["rate_min"])
        if low["rate_min"] < best["rate_max"]:
            add("금리", f"{low['rate_min']:.2f}%", "주택담보대출 최저금리",
                f"{best['term']} 예금 최고 {best['rate_max']:.2f}%보다 낮습니다. 대출·예금 금리가 역전된 구간입니다.",
                "금융감독원 금융상품한눈에", "https://finlife.fss.or.kr", "rates", rates.get("as_of"))

    applies = [a for a in applyhome.get("items", []) if a.get("apply_start")]
    if applies:
        nxt = sorted(applies, key=lambda a: a["apply_start"])[0]
        add("청약", f"{to_int(nxt.get('units')):,}세대", nxt["name"],
            f"{nxt['apply_start']} 접수 시작. {nxt.get('region', '')} {nxt.get('type', '')} 공고입니다.",
            "한국부동산원 청약홈", "https://www.applyhome.co.kr", "applyhome", applyhome.get("as_of"))

    months = trade.get("months", [])
    if months:
        last = months[-1]
        add("수출", f"{last['semiconductor'] / 100:.1f}억 달러", "월 반도체 수출",
            f"전년동월비 {last.get('yoy_semiconductor', 0):+.1f}%. 반도체가 전체 수출을 끌고 가는 구간입니다.",
            "관세청", "https://unipass.customs.go.kr", "trade", last["month"] + "-28")
        if trade.get("items"):
            top = trade["items"][0]
            add("수출", f"{top['share']:.1f}%", f"조회 품목 중 {top['name']} 비중",
                "품목 합계 기준 비중입니다. 반도체 비중이 높을수록 수출 변동성이 커집니다.",
                "관세청", "https://unipass.customs.go.kr", "trade", last["month"] + "-28")

    rows = realestate.get("items", [])
    if rows:
        latest = sorted(rows, key=lambda r: r["date"])[-1]
        add("부동산", f"{latest['price'] / 10000:.1f}억원",
            f"{latest['district']} {latest['complex']} 실거래",
            f"전용 {latest['area']}㎡ · {latest['date']} 계약. 같은 단지 최근 흐름과 비교해 보세요.",
            "국토교통부 실거래가", "https://rt.molit.go.kr", "realestate", latest["date"])

    if bids.get("items"):
        top = max(bids["items"], key=lambda b: b["price"])
        add("조달", f"{top['price'] / 100000000:.0f}억원", top["title"],
            f"{top['org']} 공고, 마감 {top['close']}. 큰 금액 공고는 컨소시엄 구성이 변수입니다.",
            "조달청 나라장터", "https://www.g2b.go.kr", "bids", bids.get("as_of"))

    weather = fieldday.get("weather", {})
    if weather.get("sun"):
        add("골프", weather["sun"]["sunset"], "오늘 일몰 시각",
            "라운딩 마지막 홀 가시광 기준입니다. 일몰 2시간 전에는 마지막 홀에 서 있어야 합니다.",
            "한국천문연구원 일출·일몰", "https://astro.kasi.re.kr", "fieldday", weather.get("date"))

    if len(items) < 4:
        note("numbers", "skipped", f"후보 {len(items)}개 — 최소 4개가 모여야 갱신")
        return
    used = {it["dataset"] for it in items}
    all_live = all((read_json(f"{ds}.json", {}) or {}).get("mode") == "live" for ds in used)
    write_json("numbers.json", {
        "as_of": today_kst().isoformat(),
        "mode": "live" if all_live else "sample",
        "fetched_at": fetched_at,
        "note": "수집값에서 자동 생성한 후보입니다. 기준일과 출처를 함께 표기하고, 갱신 지연 항목은 대본에서 제외됩니다.",
        "items": items[:10],
    })
    excluded = sum(1 for it in items[:10] if it.get("stale"))
    note("numbers", "ok", f"{min(len(items), 10)}개 후보 · 사용 가능 {min(len(items), 10) - excluded}개 · 제외 {excluded}개")


# --------------------------------------------------------------------------
# meta.json — 키·데이터 상태
# --------------------------------------------------------------------------

DATASET_META = {
    "macro": ("data/macro.json", "거시지표", "ECOS"),
    "rates": ("data/rates.json", "금리 비교", "금융상품한눈에"),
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
}


def update_meta() -> None:
    current = read_json("meta.json", {}) or {}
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
    ]

    status_by_ds = {s["dataset"]: s for s in STATE}
    datasets = []
    live = 0
    for ds, (path, label, source) in DATASET_META.items():
        payload = read_json(path.split("/")[-1], {}) or {}
        count = len(payload.get(COUNT_KEY.get(ds, "items"), []) or [])
        if ds == "fieldday":
            count = len(payload.get("courses", []) or [])
        state = "sample"
        if status_by_ds.get(ds, {}).get("state") == "ok" or payload.get("mode") == "live":
            state = "live"
        if ds == "numbers" and payload.get("mode") != "live":
            state = "sample"
        if state == "live":
            live += 1
        elif status_by_ds.get(ds, {}).get("state") == "error":
            state = "error"
        as_of = payload.get("as_of") or (payload.get("weather") or {}).get("date") or ""
        datasets.append({"id": ds, "file": path, "label": label, "source": source,
                         "state": state, "as_of": str(as_of)[:10], "items": count})

    new_meta = {
        "app": "생활경제 레이더",
        "mode": "live" if live else "sample",
        "collector_version": "1.0.0",
        "keys": keys,
        "datasets": datasets,
    }

    comparable_old = {k: current.get(k) for k in ("mode", "keys", "datasets")}
    if comparable_old != {k: new_meta[k] for k in ("mode", "keys", "datasets")}:
        new_meta["generated_at"] = dt.datetime.now(KST).isoformat(timespec="seconds")
        write_json("meta.json", new_meta)
    else:
        log("meta.json 변경 없음 — 기록 생략")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> int:
    log("생활경제 레이더 수집기 1.0.0")
    log(f"KST {dt.datetime.now(KST).strftime('%Y-%m-%d %H:%M')}")
    log(f"DATA_GO_KR_KEY {'있음' if DATA_KEY else '없음'} · "
        f"FINLIFE_KEY {'있음' if FINLIFE_KEY else '없음'} · "
        f"ECOS_KEY {'있음' if ECOS_KEY else '없음'}")

    if not (DATA_KEY or FINLIFE_KEY or ECOS_KEY):
        log("키가 하나도 없습니다 — 샘플 모드를 유지하고 data/*.json 은 건드리지 않습니다.")
        log("GitHub → Settings → Secrets and variables → Actions 에 DATA_GO_KR_KEY, FINLIFE_KEY, ECOS_KEY 를 등록하세요.")
        update_meta()
        return 0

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

    collect_numbers()
    update_meta()

    ok = sum(1 for s in STATE if s["state"] == "ok")
    log(f"완료 — 성공 {ok}개 / 건너뜀 {sum(1 for s in STATE if s['state'] == 'skipped')}개 / 오류 {sum(1 for s in STATE if s['state'] == 'error')}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
