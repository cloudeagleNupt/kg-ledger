import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import _bootstrap  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aml.agent import AMLAgent  # noqa: E402
from aml.llm import MockLLM  # noqa: E402
from serve import make_handler  # noqa: E402


class TestServe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.result = cls.agent.run()
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(cls.result, cls.agent.ontology, cls.agent.store, cls.agent.llm),
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")

    def test_report_page(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("判定对比", body)
        self.assertIn("<svg", body)

    def test_ask_page(self):
        status, body = self._get("/ask?q=" + urllib.parse.quote("哪些账户被标记为可疑？"))
        self.assertEqual(status, 200)
        self.assertIn("查询到 5 个对象", body)

    def test_api_ask(self):
        status, body = self._get("/api/ask?q=" + urllib.parse.quote("王某实际控制哪些公司？"))
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["result_ids"], ["CO1", "CO2", "CO3", "CO5"])

    def test_api_ask_missing_q(self):
        try:
            self._get("/api/ask")
            self.fail("expected 400")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)

    def test_api_objects(self):
        status, body = self._get("/api/objects/SARReport")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(len(data), 5)
        self.assertIn("rule_ids", data[0])

    def test_api_objects_unknown_type(self):
        try:
            self._get("/api/objects/Hallucinated")
            self.fail("expected 404")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)

    def test_api_audit(self):
        status, body = self._get("/api/audit")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(len(data), 21)  # 6 FlagTransaction + 5 FlagAccount + 5 FileSAR + 5 ReviewSAR
        self.assertTrue(all("entry_id" in e and "success" in e for e in data))


class TestServeSecurity(unittest.TestCase):
    """令牌认证与查询限流（公网模式）。rate_limit=2，仅 /ask 与 /api/ask 计流。"""

    @classmethod
    def setUpClass(cls):
        cls.agent = AMLAgent(llm=MockLLM())
        cls.result = cls.agent.run()
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(cls.result, cls.agent.ontology, cls.agent.store, cls.agent.llm, rate_limit=2),
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        os.environ["AML_WEB_TOKEN"] = "test-secret"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.environ.pop("AML_WEB_TOKEN", None)

    def _get(self, path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_api_rejected_without_token(self):
        status, _ = self._get("/api/audit")
        self.assertEqual(status, 401)

    def test_api_ok_with_query_token(self):
        status, body = self._get("/api/audit?token=test-secret")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)), 21)

    def test_api_ok_with_bearer(self):
        status, body = self._get("/api/audit", {"Authorization": "Bearer test-secret"})
        self.assertEqual(status, 200)

    def test_report_page_public_without_token(self):
        status, _ = self._get("/")
        self.assertEqual(status, 200)

    def test_rate_limited_after_burst(self):
        # rate_limit=2：前两次放行，第三次 429（仅 /api/ask 计流）
        h = {"Authorization": "Bearer test-secret"}
        self.assertEqual(self._get("/api/ask?q=t1", h)[0], 200)
        self.assertEqual(self._get("/api/ask?q=t2", h)[0], 200)
        self.assertEqual(self._get("/api/ask?q=t3", h)[0], 429)


if __name__ == "__main__":
    unittest.main()
