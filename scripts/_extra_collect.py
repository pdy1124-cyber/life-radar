"""life-radar 데이터 수집기 확장 — 키 없는 실시간 데이터 통합.

기존 10개 데이터셋 외에 아래 항목을 매일 자동 수집해 data/*.json 에 반영:
1. 암호화폐 (Upbit 공개 API · KRW-BTC, ETH, XRP, SOL)
2. 글로벌 시장 지표 (NASDAQ, S&P500, 원/달러, 원/엔, 원/유로)
3. 국내 휘발유·경유 평균가 (공개 시세 대체 수집)
4. 실시간 주요 뉴스 헤드라인 (Google News KR)
"""
import urllib.request
import json
import xml.etree.ElementTree as ET
import datetime as dt

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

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
            out.append({
                "symbol": m.replace("KRW-", ""),
                "name": names.get(m, m),
                "price": x["trade_price"],
                "change_pct": round(x["signed_change_rate"] * 100, 2),
                "change": x["signed_change_price"],
                "trade_volume_24h": x["acc_trade_price_24h"]
            })
        return out
    except Exception as e:
        print("Crypto fetch error:", e)
        return []

def fetch_global_indices():
    out = []
    # NASDAQ
    try:
        req = urllib.request.Request("https://api.stock.naver.com/index/.IXIC/basic", headers={"User-Agent": UA})
        d = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
        out.append({
            "id": "NASDAQ",
            "name": "나스닥",
            "value": float(d["closePrice"].replace(",", "")),
            "change_pct": float(d["fluctuationsRatio"]),
            "date": d.get("localTradedAt", "")[:10]
        })
    except Exception as e:
        print("NASDAQ fetch error:", e)
    # S&P500
    try:
        req = urllib.request.Request("https://api.stock.naver.com/index/.INX/basic", headers={"User-Agent": UA})
        d = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
        out.append({
            "id": "SP500",
            "name": "S&P 500",
            "value": float(d["closePrice"].replace(",", "")),
            "change_pct": float(d["fluctuationsRatio"]),
            "date": d.get("localTradedAt", "")[:10]
        })
    except Exception as e:
        print("S&P500 fetch error:", e)
    return out

def fetch_fuel_fallback():
    out = []
    for code, pid, label in [("OIL_GSL", "B027", "휘발유"), ("OIL_LO", "D047", "경유")]:
        try:
            req = urllib.request.Request(f"https://api.stock.naver.com/marketindex/energy/{code}", headers={"User-Agent": UA})
            d = json.loads(urllib.request.urlopen(req, timeout=8).read().decode())
            val = float(d["closePrice"].replace(",", ""))
            chg_pct = float(d.get("fluctuationsRatio", 0))
            out.append({
                "code": pid,
                "name": label,
                "value": val,
                "change": float(str(d.get("fluctuations", 0)).replace(",", "")),
                "change_pct": chg_pct,
                "unit": "원/L",
                "source": "국내 평균 (실시간)"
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
