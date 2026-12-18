"""collect.py 의 KRX 세션·숫자 파싱·12-17 장중 오류 회귀 테스트.

실행:  python3 -m unittest -v scripts/test_collect_semantics.py
"""
import datetime as dt
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

spec = importlib.util.spec_from_file_location("collect", ROOT / "scripts" / "collect.py")
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)

from market_semantics import classify, render_index  # noqa: E402

KST = collect.KST


class KrxSessionTests(unittest.TestCase):
    def test_open_phase(self):
        s = collect.krx_session(dt.datetime(2026, 12, 18, 12, 20, tzinfo=KST))
        self.assertTrue(s["verified"])
        self.assertEqual(s["phase"], "OPEN")
        self.assertEqual(s["expected_date"], "2026-12-18")
        self.assertEqual(s["close_at"], "2026-12-18T15:30:00+09:00")
        self.assertEqual(s["next_open_at"], "2026-12-21T09:00:00+09:00")

    def test_preopen(self):
        s = collect.krx_session(dt.datetime(2026, 12, 18, 8, 0, tzinfo=KST))
        self.assertEqual(s["phase"], "PRE_OPEN")
        self.assertEqual(s["expected_date"], "2026-12-17")
        self.assertEqual(s["next_open_at"], "2026-12-18T09:00:00+09:00")

    def test_postclose(self):
        s = collect.krx_session(dt.datetime(2026, 12, 18, 15, 40, tzinfo=KST))
        self.assertEqual(s["phase"], "POST_CLOSE")
        self.assertEqual(s["expected_date"], "2026-12-18")

    def test_holiday_weekend(self):
        s = collect.krx_session(dt.datetime(2026, 12, 19, 4, 20, tzinfo=KST))
        self.assertEqual(s["phase"], "HOLIDAY")
        self.assertEqual(s["expected_date"], "2026-12-18")
        self.assertEqual(s["next_open_at"], "2026-12-21T09:00:00+09:00")

    def test_krx_only_holidays(self):
        # 2026-12-31 연말휴장일 · 2026-05-01 근로자의날 — KRX 공식 휴장일(공휴일 목록과 다름)
        self.assertEqual(collect.krx_session(dt.datetime(2026, 12, 31, 10, 0, tzinfo=KST))["phase"], "HOLIDAY")
        self.assertEqual(collect.krx_session(dt.datetime(2026, 5, 1, 10, 0, tzinfo=KST))["phase"], "HOLIDAY")

    def test_verified_failure_fail_closed(self):
        s = collect.krx_session(dt.datetime(2028, 1, 3, 10, 0, tzinfo=KST))  # 달력 유효기간(2027-12-31) 밖
        self.assertFalse(s["verified"])
        idx = {"name": "코스피", "date": "2028-01-03", "value": 100, "change": 0, "change_pct": 0,
               "source_status": "OPEN", "quote_at": "2028-01-03T09:30:00+09:00",
               "observed_at": "2028-01-03T09:31:00+09:00", "fetch_state": "ok", "history": []}
        st = classify(idx, now=dt.datetime(2028, 1, 3, 9, 32, tzinfo=KST), session=s)
        self.assertEqual(st["status"], "STALE")
        self.assertFalse(st["publishable"])


class NumberParsingTests(unittest.TestCase):
    def test_zero_vs_missing(self):
        self.assertEqual(collect.parse_number("0"), 0.0)
        self.assertEqual(collect.parse_number("0.00"), 0.0)
        self.assertIsNone(collect.parse_number("."))
        self.assertIsNone(collect.parse_number(""))
        self.assertIsNone(collect.parse_number(None))
        self.assertIsNone(collect.parse_number("nan"))
        self.assertEqual(collect.parse_number("5,150.48"), 5150.48)

    def test_parse_aware_requires_tz(self):
        self.assertIsNone(collect.parse_aware("2026-12-17T12:20:00"))
        self.assertIsNotNone(collect.parse_aware("2026-12-17T12:20:00+09:00"))


class IncidentRegressionTests(unittest.TestCase):
    """12-17 장중 오류(코스피 5,121.76 OPEN) 회귀 — 실제 사고 수치 사용."""

    def _incident(self):
        return {"name": "코스피", "date": "2026-12-17", "value": 5121.76, "change": 82.07,
                "change_pct": 1.63, "source_status": "OPEN",
                "quote_at": "2026-12-17T12:20:00+09:00",
                "observed_at": "2026-12-17T12:20:44+09:00", "fetch_state": "ok",
                "history": [{"date": "2026-12-16", "close": 5039.69},
                            {"date": "2026-12-17", "close": 5122.57}]}

    def test_open_incident_not_close(self):
        now = dt.datetime(2026, 12, 17, 12, 20, 46, tzinfo=KST)
        s = collect.krx_session(now)
        idx = self._incident()
        st = classify(idx, now=now, session=s)
        self.assertEqual(st["status"], "OPEN")
        row = render_index(idx, st)
        self.assertNotIn("마감", row["blog_title"])
        self.assertIn("장중", row["blog_title"])
        # 당일 장중 값(5122.57)은 일별 종가 이력에서 제외된다
        self.assertEqual(row["series"], [5039.69])

    def test_fallback_reuse_blocked(self):
        now = dt.datetime(2026, 12, 18, 12, 20, 46, tzinfo=KST)
        s = collect.krx_session(now)
        idx = dict(self._incident(), fetch_state="fallback", date="2026-12-18",
                   stale_note="원본 시세 수집 실패 — 이전 값 재사용")
        st = classify(idx, now=now, session=s)
        self.assertFalse(st["publishable"])
        self.assertEqual(st["status"], "STALE")


if __name__ == "__main__":
    unittest.main()
