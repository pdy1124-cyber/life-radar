#!/usr/bin/env python3
"""키움 실계좌 요약 브리지 — 오사카 서버에서만 돈다.

`/opt/kiwoom/kiwoom_client.py`(이미 실주문·잔고 조회에 쓰는 클라이언트)를 그대로 불러
예수금·잔고를 읽고, **생활경제 레이더가 공개 페이지에 쓸 수 있는 최소 정보**만 JSON으로 남긴다.

- 계좌번호·앱키·시크릿은 절대 출력·기록하지 않는다(마스킹 값만).
- 기본은 금액 비공개: 보유 종목 수·수익률(%)·기준 시각만 남긴다.
- 금액까지 남기려면 환경변수 LIFE_RADAR_PUBLISH_AMOUNTS=1 (공개 페이지에 금액이 보인다).
- 토큰 발급이 막히는 시간대(장 시작 전 등)에는 마지막 성공 기록(state/check_account.log)으로
  대체하고 state="delayed" 로 남긴다. 값을 지어내지 않는다.

사용:
  /opt/kiwoom/venv/bin/python scripts/kiwoom_bridge.py \
      --out /opt/life-radar-sync/state/kiwoom_summary.json [--publish-amounts]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

KST = dt.timezone(dt.timedelta(hours=9))
KIWOOM_DIR = Path(os.environ.get("KIWOOM_CLIENT_DIR", "/opt/kiwoom"))
KIWOOM_KEYS_DIR = Path(os.environ.get("KIWOOM_KEYS_DIR", str(KIWOOM_DIR / "keys")))
LOG_FILE = KIWOOM_DIR / "state" / "check_account.log"


def log(msg: str) -> None:
    print(msg, flush=True)


def client_kwargs() -> dict:
    """KiwoomClient 키 파일 경로 보정.

    /opt/kiwoom/kiwoom_client.py 의 기본 경로는 원래 작업공간(work/kiwoom/)을 전제로
    WORK_ROOT/downloads/67546330_appkey.txt 를 본다. 서버에서는 그 경로가 /downloads/...
    로 계산돼 키 파일을 찾지 못한다(2026-12-18 delayed 원인).
    환경변수(KIWOOM_APPKEY·KIWOOM_SECRETKEY)가 있으면 그대로 쓰고, 없으면
    /opt/kiwoom/keys/ 의 키 파일을 명시적으로 넘긴다. 키 값은 읽어서 로그에 남기지 않는다.
    """
    kwargs: dict = {}
    if not os.environ.get("KIWOOM_APPKEY"):
        kf = Path(os.environ.get("KIWOOM_APPKEY_FILE") or (KIWOOM_KEYS_DIR / "67546330_appkey.txt"))
        if kf.is_file():
            kwargs["key_file"] = kf
    if not os.environ.get("KIWOOM_SECRETKEY"):
        sf = Path(os.environ.get("KIWOOM_SECRETKEY_FILE") or (KIWOOM_KEYS_DIR / "67546330_secretkey.txt"))
        if sf.is_file():
            kwargs["secret_file"] = sf
    return kwargs


def key_state() -> str:
    if os.environ.get("KIWOOM_APPKEY") and os.environ.get("KIWOOM_SECRETKEY"):
        return "env"
    kf = Path(os.environ.get("KIWOOM_APPKEY_FILE") or (KIWOOM_KEYS_DIR / "67546330_appkey.txt"))
    sf = Path(os.environ.get("KIWOOM_SECRETKEY_FILE") or (KIWOOM_KEYS_DIR / "67546330_secretkey.txt"))
    return "file" if (kf.is_file() and sf.is_file()) else "missing"


def last_ok_from_log() -> dict | None:
    """check_account.log 의 마지막 성공 줄에서 보유 종목 수·평가금액을 읽는다."""
    try:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if "ok=True" not in line:
            continue
        m = re.search(r"\[([\d\-: ]+) KST\]", line)
        at = m.group(1).strip() if m else ""
        hold = re.search(r"보유=(\d+)종목", line)
        deposit = re.search(r"예수금=([\d,]+)원", line)
        value = re.search(r"평가=([\d,]+)원", line)
        try:
            stamp = dt.datetime.strptime(at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
        except ValueError:
            stamp = None
        out = {
            "from_log": True,
            "checked_at": stamp.isoformat(timespec="seconds") if stamp else "",
            "holdings_count": int(hold.group(1)) if hold else None,
        }
        if deposit:
            out["deposit"] = int(deposit.group(1).replace(",", ""))
        if value:
            out["value"] = int(value.group(1).replace(",", ""))
        return out
    return None


def summary_from_client(publish_amounts: bool) -> dict:
    sys.path.insert(0, str(KIWOOM_DIR))
    from kiwoom_client import KiwoomClient  # noqa: PLC0415 — 서버에만 있는 모듈

    # 이 브리지는 읽기 전용이다 — 잔고·예수금 조회만 호출하고 주문 함수는 부르지 않는다.
    client = KiwoomClient(**client_kwargs())
    out: dict = {"from_log": False, "checked_at": dt.datetime.now(KST).isoformat(timespec="seconds")}
    dep = client.get_deposit()
    bal = client.get_balance()
    totals = bal.get("totals") or {}
    out["holdings_count"] = int(bal.get("count") or 0)
    out["pnl_pct"] = round(float(totals.get("총수익률") or 0.0), 2)
    out["deposit_ok"] = int(dep.get("주문가능금액") or 0) > 0
    if publish_amounts:
        out["value"] = int(totals.get("총평가금액") or 0)
        out["pnl"] = int(totals.get("총평가손익") or 0)
        out["deposit"] = int(dep.get("예수금") or 0)
        out["orderable"] = int(dep.get("주문가능금액") or 0)
    holdings = []
    for h in (bal.get("holdings") or [])[:12]:
        row = {"name": str(h.get("name") or "")[:40], "code": str(h.get("code") or ""),
               "qty": h.get("qty"), "pnl_pct": round(float(h.get("수익률") or 0.0), 2)}
        if publish_amounts:
            row.update({"avg_price": h.get("매입가"), "price": h.get("현재가")})
        holdings.append(row)
    out["holdings"] = holdings
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/life-radar-sync/state/kiwoom_summary.json")
    ap.add_argument("--publish-amounts", action="store_true",
                    default=os.environ.get("LIFE_RADAR_PUBLISH_AMOUNTS", "") == "1")
    args = ap.parse_args()

    payload: dict = {
        "broker": "키움",
        "source": "키움 REST API",
        "state": "missing",
        "publish_amounts": bool(args.publish_amounts),
        "masked_account": "****-**-**",
        "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "key_state": key_state(),
        "read_only": True,
        "order_capable": False,
    }
    try:
        payload.update(summary_from_client(args.publish_amounts))
        payload["state"] = "linked"
        payload["note"] = "키움 REST API 실시간 조회 (읽기 전용 · 주문 미호출)"
    except Exception as exc:  # noqa: BLE001 — 토큰 차단·네트워크 문제는 마지막 기록으로 대체
        log(f"키움 조회 실패: {type(exc).__name__} {str(exc)[:160]}")
        payload["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        fallback = last_ok_from_log()
        if fallback:
            payload.update(fallback)
            payload["state"] = "delayed"
            payload["note"] = ("키움 API 조회 실패 — 마지막 성공 점검 기록으로 표시 "
                               f"({type(exc).__name__})")[:160]
        else:
            payload["state"] = "error"
            payload["note"] = f"키움 조회 실패({type(exc).__name__}) · 성공 기록 없음"

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"→ {out} state={payload['state']} holdings={payload.get('holdings_count')} "
        f"pnl_pct={payload.get('pnl_pct')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
