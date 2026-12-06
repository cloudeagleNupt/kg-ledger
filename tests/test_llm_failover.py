"""FailoverLLM：主端点故障自动切换备用端点（Moonshot 429 → DeepSeek 场景）。"""
import time
import unittest
import urllib.error
from unittest import mock

import _bootstrap  # noqa: F401

from aml.llm import FailoverLLM, MockLLM, OpenAICompatLLM, default_client


class _Fake:
    """鸭式假端点：记录调用，可按需抛错。"""

    def __init__(self, name: str, exc: Exception | None = None):
        self.name = name
        self.exc = exc
        self.calls: list[str] = []
        self.last_usage: dict = {"provider": name}

    def __getattr__(self, method: str):
        def _fn(*args):
            self.calls.append(method)
            if self.exc:
                raise self.exc
            return f"ok:{self.name}:{method}"
        return _fn


class TestFailover(unittest.TestCase):
    def test_primary_used_when_healthy(self):
        p, f = _Fake("api:moonshot"), _Fake("api:deepseek")
        fo = FailoverLLM(p, f)
        self.assertEqual(fo.complete("s", "q"), "ok:api:moonshot:complete")
        self.assertEqual(fo.failovers, 0)
        self.assertIn("→api:moonshot", fo.name)

    def test_runtime_error_switches_to_fallback(self):
        p, f = _Fake("api:moonshot", RuntimeError("LLM 已熔断")), _Fake("api:deepseek")
        fo = FailoverLLM(p, f)
        self.assertEqual(fo.complete("s", "q"), "ok:api:deepseek:complete")
        self.assertEqual(fo.failovers, 1)
        self.assertIn("→api:deepseek", fo.name)      # name 暴露活跃提供方（审计可溯）

    def test_cooldown_sticks_to_fallback_then_recovers(self):
        p, f = _Fake("api:moonshot", RuntimeError("429")), _Fake("api:deepseek")
        fo = FailoverLLM(p, f, cooldown_sec=0.05)
        fo.complete("s", "q")                        # 触发切换
        fo.complete("s", "q")                        # 冷却期内：不再试主端点
        self.assertEqual(p.calls, ["complete"])      # 主端点只被打过一次
        self.assertEqual(f.calls, ["complete", "complete"])
        time.sleep(0.06)                             # 冷却结束
        p.exc = None                                 # 主端点恢复
        self.assertEqual(fo.complete("s", "q"), "ok:api:moonshot:complete")
        self.assertEqual(fo.failovers, 1)            # 无新增切换

    def test_network_error_also_switches(self):
        p = _Fake("api:moonshot", urllib.error.URLError("连接拒绝"))
        f = _Fake("api:deepseek")
        fo = FailoverLLM(p, f)
        self.assertEqual(fo.explain("facts"), "ok:api:deepseek:explain")
        self.assertEqual(fo.failovers, 1)

    def test_all_methods_routed(self):
        p = _Fake("api:moonshot", RuntimeError("429"))
        f = _Fake("api:deepseek")
        fo = FailoverLLM(p, f)
        fo.extract_registry("reg", "text")
        fo.judge("dossier")
        fo.generate_query_spec("q", "s", "d")
        self.assertEqual(set(f.calls),
                         {"complete" if False else "extract_registry", "judge", "generate_query_spec"})

    def test_last_usage_delegates_to_active(self):
        p, f = _Fake("api:moonshot", RuntimeError("429")), _Fake("api:deepseek")
        fo = FailoverLLM(p, f)
        self.assertEqual(fo.last_usage, {"provider": "api:moonshot"})
        fo.complete("s", "q")
        self.assertEqual(fo.last_usage, {"provider": "api:deepseek"})


class TestDefaultClientWiring(unittest.TestCase):
    ENV = {"AML_LLM_API_KEY": "k-primary",
           "AML_LLM_FALLBACK_API_KEY": "k-fallback"}

    def test_failover_wrapped_when_fallback_key_set(self):
        with mock.patch.dict("os.environ", self.ENV, clear=True):
            client = default_client()
        self.assertIsInstance(client, FailoverLLM)
        self.assertEqual(client.fallback.model, "deepseek-chat")
        self.assertEqual(client.fallback.base_url, "https://api.deepseek.com/v1")
        self.assertEqual(client.primary.api_key, "k-primary")

    def test_plain_client_without_fallback_key(self):
        with mock.patch.dict("os.environ", {"AML_LLM_API_KEY": "k"}, clear=True):
            client = default_client()
        self.assertIsInstance(client, OpenAICompatLLM)
        self.assertNotIsInstance(client, FailoverLLM)

    def test_mock_when_no_key(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch("aml.llm._env_or_file", return_value=""):
                self.assertIsInstance(default_client(), MockLLM)


if __name__ == "__main__":
    unittest.main()
