"""collect.py HTTP 재시도·백오프 + 마지막 정상값 유지 회귀 테스트 (2026-12-29).

배경: 2026-12-29 06:20 KST life-radar 정기 수집에서 국토부 실거래 API 호출
(api_xml_items → urllib.request.urlopen 단발 호출)이 RemoteDisconnected 로 실패해
realestate 1건이 오류로 떨어졌다. 재시도/백오프와 실패 시 마지막 정상값 유지
(stale 표시·타임스탬프 보존)를 검증한다.

실행:  python3 -m unittest -v scripts/test_http_retry.py
"""
import copy
import http.client
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

spec = importlib.util.spec_from_file_location("collect_retry_test", ROOT / "scripts" / "collect.py")
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)

XML_OK = b"""<?xml version="1.0" encoding="UTF-8"?>
<result>
  <header><resultCode>00</resultCode><resultMsg>NORMAL SERVICE.</resultMsg></header>
  <body><items>
    <item>
      <dealAmount>120,000</dealAmount><dealYear>2026</dealYear><dealMonth>12</dealMonth>
      <dealDay>1</dealDay><umdNm>\xec\x97\xad\xec\xb4\x8c\xeb\x8f\x99</umdNm>
      <aptNm>\xed\x85\x8c\xec\x8a\xa4\xed\x8a\xb8</aptNm><excluUseAr>84.5</excluUseAr>
      <floor>5</floor><buildYear>2010</buildYear>
    </item>
  </items></body>
</result>
"""


class FakeResponse:
    def __init__(self, status=200, body=b""):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, body=b'{"message":"server error"}', url="https://example.test/api"):
    return urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(body))


class RetryBackoffTests(unittest.TestCase):
    def setUp(self):
        collect.STATE.clear()
        self.sleeps = []

    def _patch_sleep(self):
        return mock.patch.object(collect.time, "sleep", side_effect=lambda s: self.sleeps.append(s))

    def test_retryable_error_classification(self):
        self.assertTrue(collect._is_retryable_error(http.client.RemoteDisconnected("Remote end closed connection without response")))
        self.assertTrue(collect._is_retryable_error(ConnectionResetError("reset")))
        self.assertTrue(collect._is_retryable_error(TimeoutError("timed out")))
        self.assertTrue(collect._is_retryable_error(urllib.error.URLError(http.client.RemoteDisconnected("closed"))))
        self.assertTrue(collect._is_retryable_error(http_error(503)))
        self.assertTrue(collect._is_retryable_error(http_error(429)))
        self.assertFalse(collect._is_retryable_error(http_error(400)))
        self.assertFalse(collect._is_retryable_error(http_error(401)))
        self.assertFalse(collect._is_retryable_error(http_error(403)))
        self.assertFalse(collect._is_retryable_error(ValueError("bad data")))

    def test_backoff_is_exponential_with_jitter_and_cap(self):
        with mock.patch.object(collect.random, "uniform", return_value=0.0):
            # equal jitter: ceiling/2 ~ ceiling
            delays = [collect._http_backoff(i) for i in range(6)]
        self.assertEqual(delays, [0.75, 1.5, 3.0, 6.0, 6.0, 6.0])  # cap 12 → 절반 6.0
        with mock.patch.object(collect.random, "uniform", side_effect=lambda a, b: b):
            highs = [collect._http_backoff(i) for i in range(4)]
        self.assertEqual(highs, [1.5, 3.0, 6.0, 12.0])

    def test_remote_disconnected_then_success_retries(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")
            return FakeResponse(200, XML_OK)

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             self._patch_sleep():
            rows = collect.api_xml_items("https://example.test/getRTMSDataSvcAptTrade",
                                         {"LAWD_CD": "11380", "DEAL_YMD": "202612"}, "KEY")

        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["dealAmount"], "120,000")
        self.assertEqual(self.sleeps, [0.75, 1.5])  # 지수 백오프 + 지터(0)

    def test_http_5xx_retries_then_success_and_4xx_not_retried(self):
        calls = {"n": 0}

        def fake_5xx(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise http_error(503)
            return FakeResponse(200, b'{"ok": true}')

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=fake_5xx), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             self._patch_sleep():
            payload = collect.get_json("https://example.test/api?serviceKey=SECRET")
        self.assertEqual(payload, {"ok": True})
        self.assertEqual(calls["n"], 2)
        self.assertEqual(len(self.sleeps), 1)

        calls4 = {"n": 0}

        def fake_400(req, timeout=None):
            calls4["n"] += 1
            raise http_error(400, b'{"message":"bad key"}')

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=fake_400), \
             self._patch_sleep():
            with self.assertRaises(ValueError):
                collect.get_json("https://example.test/api")
        self.assertEqual(calls4["n"], 1)
        self.assertEqual(self.sleeps, [0.75])

    def test_all_attempts_exhausted_raises_and_logs(self):
        calls = {"n": 0}

        def always_dc(req, timeout=None):
            calls["n"] += 1
            raise http.client.RemoteDisconnected("Remote end closed connection without response")

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=always_dc), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             self._patch_sleep(), \
             mock.patch.object(collect, "log") as fake_log:
            with self.assertRaises(http.client.RemoteDisconnected):
                collect.api_xml_items("https://example.test/getRTMSDataSvcAptTrade", {}, "KEY")
        self.assertEqual(calls["n"], collect.HTTP_RETRIES + 1)  # 1 + 3 = 4
        logs = "\n".join(str(c.args[0]) for c in fake_log.call_args_list if c.args)
        self.assertIn("재시도 1/3", logs)
        self.assertIn("재시도 3/3", logs)
        self.assertIn("요청 실패", logs)
        self.assertIn("RemoteDisconnected", logs)
        self.assertNotIn("serviceKey", logs)

    def test_total_time_budget_stops_retries(self):
        calls = {"n": 0, "timeouts": []}
        clock = {"t": 1000.0}

        def fake_monotonic():
            return clock["t"]

        def slow_fail(req, timeout=None):
            calls["n"] += 1
            calls["timeouts"].append(timeout)
            clock["t"] += 40.0  # 시도마다 40초 소요 → 90초 예산에서 4번째 시도 전 중단
            raise http.client.RemoteDisconnected("closed")

        def fake_sleep(s):
            self.sleeps.append(s)

        with mock.patch.object(collect.time, "monotonic", side_effect=fake_monotonic), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             mock.patch.object(collect.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(collect.urllib.request, "urlopen", side_effect=slow_fail):
            with self.assertRaises(http.client.RemoteDisconnected):
                collect.api_xml_items("https://example.test/getRTMS", {}, "KEY")
        self.assertEqual(calls["n"], 3)  # 40 + 40 + 40초 → 4번째 시도 전 예산 90초 초과 중단
        self.assertEqual(calls["timeouts"], [30.0, 30.0, 10.0])  # 남은 예산으로 타임아웃 축소
        self.assertLessEqual(calls["n"], collect.HTTP_RETRIES + 1)

    def test_normal_200_passes_through_without_retry(self):
        with mock.patch.object(collect.urllib.request, "urlopen",
                               return_value=FakeResponse(200, b'{"value": 1}')), \
             self._patch_sleep():
            self.assertEqual(collect.get_json("https://example.test/api"), {"value": 1})
        with mock.patch.object(collect.urllib.request, "urlopen",
                               return_value=FakeResponse(200, XML_OK)), \
             self._patch_sleep():
            rows = collect.api_xml_items("https://example.test/xml", {}, "KEY")
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.sleeps, [])

    def test_get_text_retries_and_respects_encoding(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionResetError("reset by peer")
            return FakeResponse(200, "종가".encode("euc-kr"))

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             self._patch_sleep():
            text = collect.get_text("https://example.test/chart", encoding="euc-kr")
        self.assertEqual(text, "종가")
        self.assertEqual(calls["n"], 2)


class RealestateLastGoodValueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.old_data = copy.deepcopy(collect.DATA)
        self.old_key = collect.DATA_KEY
        collect.DATA = self.data_dir
        collect.DATA_KEY = "TEST_KEY"
        collect.STATE.clear()
        self.prev = {
            "as_of": "2026-12-28",
            "mode": "live",
            "source": "국토교통부 아파트 매매 실거래가 (RTMSDataSvcAptTradeDev)",
            "items": [{"district": "서울 은평구", "complex": "기존단지", "price": 90000, "date": "2026-12-20"}],
        }
        (self.data_dir / "realestate.json").write_text(json.dumps(self.prev, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        collect.DATA = self.old_data
        collect.DATA_KEY = self.old_key
        collect.STATE.clear()
        self.tmp.cleanup()

    def test_retry_success_updates_realestate(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")
            return FakeResponse(200, XML_OK)

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=fake_urlopen), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             mock.patch.object(collect.time, "sleep", lambda s: None):
            collect.collect_realestate()

        self.assertEqual(collect.STATE[-1]["dataset"], "realestate")
        self.assertEqual(collect.STATE[-1]["state"], "ok")
        new = json.loads((self.data_dir / "realestate.json").read_text(encoding="utf-8"))
        self.assertEqual(len(new["items"]), 15)  # 15개 요청(5개 구 × 3개월) × 1건
        self.assertEqual(new["items"][0]["complex"], "테스트")

    def test_all_fail_keeps_last_good_file_and_marks_stale(self):
        before_bytes = (self.data_dir / "realestate.json").read_bytes()
        calls = {"n": 0}

        def always_dc(req, timeout=None):
            calls["n"] += 1
            raise http.client.RemoteDisconnected("Remote end closed connection without response")

        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=always_dc), \
             mock.patch.object(collect.random, "uniform", return_value=0.0), \
             mock.patch.object(collect.time, "sleep", lambda s: None):
            collect.collect_realestate()

        # 파일은 한 바이트도 덮어쓰지 않는다(빈 값/0 덮어쓰기 금지)
        self.assertEqual((self.data_dir / "realestate.json").read_bytes(), before_bytes)
        self.assertEqual(collect.STATE[-1]["dataset"], "realestate")
        self.assertEqual(collect.STATE[-1]["state"], "error")
        self.assertIn("RemoteDisconnected", collect.STATE[-1]["message"])
        # 첫 요청(은평구·이번 달)에서 4회 시도 모두 실패하면 데이터셋을 중단하고 기존 파일 유지
        self.assertEqual(calls["n"], collect.HTTP_RETRIES + 1)

        # meta.json 에 stale 표시·타임스탬프 보존이 남는다
        (self.data_dir / "meta.json").write_text(json.dumps({
            "datasets": [{"id": "realestate", "last_ok_at": "2026-12-28T16:10:51+09:00"}]
        }, ensure_ascii=False), encoding="utf-8")
        collect.update_meta()
        meta = json.loads((self.data_dir / "meta.json").read_text(encoding="utf-8"))
        row = next(d for d in meta["datasets"] if d["id"] == "realestate")
        self.assertEqual(row["state"], "error")
        self.assertEqual(row["run_state"], "error")
        self.assertTrue(row["stale"])
        self.assertEqual(row["last_ok_at"], "2026-12-28T16:10:51+09:00")
        self.assertEqual(row["as_of"], "2026-12-28")
        self.assertEqual(row["items"], 1)
        self.assertTrue(row["last_error_at"])
        self.assertIn("RemoteDisconnected", row["error"])
        self.assertIn("마지막 정상값 유지", row["stale_note"])
        self.assertEqual(meta["last_run"]["state"], "partial")
        self.assertEqual(meta["last_run"]["failed"], 1)

    def test_meta_ok_after_success_clears_stale(self):
        # 이전 실행이 error 였어도 이번에 ok 이면 stale 표시 없이 last_ok_at 갱신
        (self.data_dir / "meta.json").write_text(json.dumps({
            "datasets": [{"id": "realestate", "last_ok_at": "2026-12-28T16:10:51+09:00", "stale": True}]
        }, ensure_ascii=False), encoding="utf-8")
        collect.STATE.append({"dataset": "realestate", "state": "ok", "message": "120건",
                              "at": "2026-12-29T12:20:00+09:00"})
        collect.update_meta()
        meta = json.loads((self.data_dir / "meta.json").read_text(encoding="utf-8"))
        row = next(d for d in meta["datasets"] if d["id"] == "realestate")
        self.assertEqual(row["state"], "live")
        self.assertEqual(row["run_state"], "ok")
        self.assertNotIn("stale", row)
        self.assertNotIn("error", row)
        self.assertNotEqual(row["last_ok_at"], "2026-12-28T16:10:51+09:00")
        self.assertEqual(meta["last_run"]["state"], "ok")


if __name__ == "__main__":
    unittest.main()
