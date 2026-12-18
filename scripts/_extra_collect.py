"""life-radar 데이터 수집기 확장 — 키 없는 실시간 데이터 통합.

기존 10개 데이터셋 외에 아래 항목을 매일 자동 수집해 data/*.json 에 반영:
1. 암호화폐 (Upbit 공개 API · KRW-BTC, ETH, XRP, SOL) — 거래 시각·등락률 기준 명시
2. 글로벌 시장 지표 (NASDAQ, S&P500) — 원본 시장 상태·시세 시각 포함
3. 국내 휘발유·경유 평균가 (공개 시세 대체 수집) — 기준일 미제공 표시(대본 사용 차단)
4. 실시간 주요 뉴스 헤드라인 (Google News KR)

닷(ChatGPT) P0/P1 검토 반영: 시세 시각·원본 상태·기준일을 지어내지 않고 원본 그대로 남긴다.
"""
import datetime as dt
import json
import re
import urllib.request
import xml.etree.ElementTree as ET

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
KST = dt.timezone(dt.timedelta(hours=9))


def _aware(value):
    """시간대가 붙은 ISO 시각만 통과시킨다."""
    if not value:
        return None
    try:
        t = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).replace(",", "").strip()
    if not text or text in (".", "-", "--", "N/A", "NaN", "nan"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def fetch_crypto():
    try:
        req = urllib.request.Request(
            "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH,KRW-XRP,KRW-SOL",
            headers={"User-Agent": UA}
        )
        res = urllib.request.urlopen(req, timeout=10)
        items = json.loads(res.read().decode())
        names = {"KRW-BTC": "비트코인", "KRW-ETH": "이더리움", "KRW-XRP": "리플", "KRW-SOL": "솔라나"}
        out = []
        for x in items:
            m = x["market"]
            ts = x.get("trade_timestamp")
            quote_at = (dt.datetime.fromtimestamp(ts / 1000, KST).isoformat(timespec="seconds")
                        if isinstance(ts, (int, float)) else None)
            out.append({
                "symbol": m.replace("KRW-", ""),
                "name": names.get(m, m),
                "price": x["trade_price"],
                "change_pct": round(x["signed_change_rate"] * 100, 2),
                "change": x["signed_change_price"],
                "change_basis": "전일 종가 대비 (업비트 KRW 마켓)",
                "trade_volume_24h": x["acc_trade_price_24h"],
                "trade_volume_basis": "최근 24시간 거래대금",
                "quote_at": quote_at,
                "source_status": "OPEN",
                "fetch_state": "ok",
                "source": "업비트",
            })
        return out
    except Exception as e:
        print("Crypto fetch error:", e)
        return []


def fetch_global_indices():
    out = []
    for idx_id, name, code in (("NASDAQ", "나스닥", ".IXIC"), ("SP500", "S&P 500", ".INX")):
        try:
            req = urllib.request.Request(f"https://api.stock.naver.com/index/{code}/basic",
                                         headers={"User-Agent": UA})
            d = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
            price = _num(d.get("closePrice"))
            pct = _num(d.get("fluctuationsRatio"))
            change = _num(d.get("compareToPreviousClosePrice"))
            if price is None or pct is None:
                print(f"{idx_id} value missing — skip")
                continue
            q_at = _aware(d.get("localTradedAt"))
            out.append({
                "id": idx_id,
                "name": name,
                "value": price,
                "change": change,
                "change_pct": pct,
                "date": q_at.date().isoformat() if q_at else None,
                "quote_at": q_at.isoformat(timespec="seconds") if q_at else None,
                "source_status": str(d.get("marketStatus") or "").strip().upper(),
                "market_status": str(d.get("marketStatus") or "").strip().upper(),
                "currency": "USD",
                "exchange_timezone": "America/New_York",
                "fetch_state": "ok",
                "source": "네이버 금융(미국 지수)",
            })
        except Exception as e:
            print(f"{idx_id} fetch error:", e)
    return out


def fetch_fuel_fallback():
    """오피넷 키가 없을 때의 대체 수집. 원천(네이버 금융 에너지)은 기준일을 제공하지 않으므로
    date=None, fetch_state=fallback 으로 남기고 대본 생성에서 제외한다."""
    out = []
    now_iso = dt.datetime.now(KST).isoformat(timespec="seconds")
    for code, pid, label in [("OIL_GSL", "B027", "휘발유"), ("OIL_LO", "D047", "경유")]:
        try:
            req = urllib.request.Request(f"https://api.stock.naver.com/marketindex/energy/{code}",
                                         headers={"User-Agent": UA})
            d = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
            val = _num(d.get("closePrice"))
            if val is None:
                print(f"Fuel fallback value missing ({code})")
                continue
            q_at = _aware(d.get("localTradedAt"))
            out.append({
                "id": pid,
                "code": pid,
                "name": label,
                "value": val,
                "change": _num(d.get("fluctuations")) or 0.0,
                "change_pct": _num(d.get("fluctuationsRatio")) or 0.0,
                "unit": "원/L",
                "date": None,
                "quote_at": q_at.astimezone(KST).isoformat(timespec="seconds") if q_at else None,
                "observed_at": now_iso,
                "source_status": str(d.get("marketStatus") or "").strip().upper(),
                "fetch_state": "fallback",
                "stale": True,
                "stale_note": "대체 수집값 — 원천이 기준일을 제공하지 않음",
                "basis_note": "네이버 금융 에너지(한국석유공사 오피넷 인용)는 기준일을 제공하지 않음",
                "source": "네이버 금융 에너지(한국석유공사 오피넷 인용)",
                "source_url": "https://m.stock.naver.com/marketindex/energy/OIL_GSL",
            })
        except Exception as e:
            print(f"Fuel fallback error ({code}):", e)
    return out


def fetch_news():
    try:
        req = urllib.request.Request("https://news.google.com/rss?hl=ko&gl=KR&ceid=KR:ko", headers={"User-Agent": UA})
        xml = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "replace")
        root = ET.fromstring(xml)
        items = root.findall(".//item")[:10]
        out = []
        for it in items:
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            pub = (it.findtext("pubDate") or "").strip()
            # 소스 분리 (예: '제목 - 언론사')
            source = ""
            if " - " in title:
                parts = title.rsplit(" - ", 1)
                title = parts[0]
                source = parts[1]
            out.append({
                "title": title,
                "source": source,
                "link": link,
                "pub_date": pub
            })
        return out
    except Exception as e:
        print("News fetch error:", e)
        return []


if __name__ == "__main__":
    print("Testing extra collectors...")
    c = fetch_crypto()
    print("Crypto count:", len(c))
    g = fetch_global_indices()
    print("Global count:", len(g))
    f = fetch_fuel_fallback()
    print("Fuel count:", len(f))
    n = fetch_news()
    print("News count:", len(n))
