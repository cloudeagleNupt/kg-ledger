"""Pluggable LLM client.

The LLM has exactly two jobs in this system — both assistive, never decisive:

1. **Extract** structured entities/relations from unstructured text (business
   registry snapshots) so they can be validated and loaded into the ontology.
2. **Explain** rule hits in natural language, and (for the comparison column)
   produce a free-form judgment to show what "pure LLM" looks like.

If ``AML_LLM_API_KEY`` is set, an OpenAI-compatible endpoint is used
(``AML_LLM_BASE_URL`` / ``AML_LLM_MODEL``). Otherwise a deterministic
:class:`MockLLM` stands in so the whole demo runs offline.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path


class LLMClient:
    """Interface used by the agent."""

    name = "base"

    def complete(self, system: str, prompt: str) -> str:
        """Generic completion (real API clients only; mock raises NotImplementedError)."""
        raise NotImplementedError

    def extract_registry(self, registry_id: str, text: str) -> dict:
        """Parse a registry snapshot into {name, registered_capital,
        business_scope, established_date, address_detail, address_is_virtual}."""
        raise NotImplementedError

    def judge(self, dossier: str) -> str:
        """Free-form suspicion judgment over an account dossier (comparison path)."""
        raise NotImplementedError

    def explain(self, facts: str) -> str:
        """Natural-language explanation of structured rule hits."""
        raise NotImplementedError

    def generate_query_spec(self, question: str, schema: str, dsl_doc: str) -> dict:
        """Turn a natural-language question into a structured query spec.

        The spec must conform to the DSL in ``dsl_doc`` and may only use
        schema elements listed in ``schema``. Return {"error": ...} when the
        question cannot be mapped.
        """
        raise NotImplementedError


# ---------------------------------------------------------------------------
# OpenAI-compatible client
# ---------------------------------------------------------------------------


class OpenAICompatLLM(LLMClient):
    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.name = f"api:{model}"
        # kimi-k3 等新一代模型仅允许 temperature=1；环境变量缺失时读 .env.local
        self.temperature = float(os.environ.get("AML_LLM_TEMPERATURE", "")
                                 or _env_or_file("AML_LLM_TEMPERATURE") or 0)
        self.last_usage: dict = {}  # usage field from the most recent API response

    def complete(self, system: str, prompt: str) -> str:
        return self._complete(system, prompt)

    _strikes = 0  # 类级熔断计数：连续 429/5xx 达 3 次后快速失败，由调用方降级

    def _complete(self, system: str, prompt: str) -> str:
        """429/5xx 指数退避重试（10s/30s）；连续失败 3 次熔断——
        之后的调用立即失败（不再逐笔等重试），由调用方走降级路径。"""
        if type(self)._strikes >= 3:
            raise RuntimeError("LLM 已熔断（连续 3 次 429/5xx），本次调用快速失败")
        for delay in (0, 10, 30):
            if delay:
                time.sleep(delay)
            try:
                out = self._call(system, prompt)
                type(self)._strikes = 0
                return out
            except urllib.error.HTTPError as e:
                if e.code == 429 or 500 <= e.code < 600:
                    type(self)._strikes += 1
                    continue
                raise
        raise RuntimeError("LLM 重试后仍失败（429/5xx）")

    def _call(self, system: str, prompt: str) -> str:
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps({
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "temperature": self.temperature,
            }).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        # Moonshot 高峰期响应常超 60s（实测 54s 成功、61s 超时交替），超时上限可配
        _timeout = float(os.environ.get("AML_LLM_TIMEOUT", "120")
                         or _env_or_file("AML_LLM_TIMEOUT") or 120)
        with urllib.request.urlopen(req, timeout=_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.last_usage = body.get("usage") or {}
        return body["choices"][0]["message"]["content"]

    def extract_registry(self, registry_id: str, text: str) -> dict:
        system = (
            "你是信息抽取器。从工商登记文本中抽取字段，只输出 JSON，不要输出其他内容。"
            "字段：name(企业名), registered_capital(注册资本，数字，单位元，"
            "注意文本中的万元要换算), business_scope(经营范围原文), "
            "established_date(成立日期，如2025-06), "
            "address_detail(注册地址原文), "
            "address_is_virtual(布尔值：地址为集群注册/挂靠/虚拟地址时为true，实际办公/自有物业时为false)。"
        )
        out = self._complete(system, text)
        m = re.search(r"\{.*\}", out, re.S)
        return json.loads(m.group(0)) if m else {}

    def judge(self, dossier: str) -> str:
        system = "你是反洗钱分析师。根据账户档案判断该账户是否涉嫌洗钱，给出结论和理由。"
        return self._complete(system, dossier)

    def explain(self, facts: str) -> str:
        system = (
            "你是反洗钱报告撰写人。仅根据给定的结构化事实撰写一段可疑交易说明，"
            "不得添加任何事实中不存在的规则、对象、关系或数字。"
        )
        return self._complete(system, facts)

    def generate_query_spec(self, question: str, schema: str, dsl_doc: str) -> dict:
        system = (
            "你是本体查询生成器。根据用户问题生成查询规格 JSON。\n\n"
            f"{schema}\n\n{dsl_doc}"
        )
        out = self._complete(system, question)
        m = re.search(r"\{.*\}", out, re.S)
        try:
            return json.loads(m.group(0)) if m else {"error": f"LLM 输出非 JSON: {out[:100]}"}
        except json.JSONDecodeError as e:
            return {"error": f"LLM 输出 JSON 解析失败: {e}"}


# ---------------------------------------------------------------------------
# Deterministic offline stand-in
# ---------------------------------------------------------------------------


class FailoverLLM(LLMClient):
    """主端点故障自动切换备用端点（如 Moonshot 429 → DeepSeek）。

    行为：默认走主端点；主端点 RuntimeError（含熔断）/ URLError / 网络错误 →
    立即切换备用端点重试本次调用，并进入冷却期（默认 10 分钟）——冷却内直接走备用
    （不再逐笔等主端点重试），冷却结束自动回探主端点。
    切换次数计入 self.failovers；name 暴露当前活跃提供方（审计日志可溯源）。
    """

    def __init__(self, primary: "OpenAICompatLLM", fallback: "OpenAICompatLLM",
                 cooldown_sec: float = 600) -> None:
        self.primary = primary
        self.fallback = fallback
        self.cooldown_sec = cooldown_sec
        self.failovers = 0
        self._failover_until = 0.0

    def _on_fallback(self) -> bool:
        return time.time() < self._failover_until

    @property
    def name(self) -> str:
        active = self.fallback if self._on_fallback() else self.primary
        return f"failover[{self.primary.name}|{self.fallback.name}→{active.name}]"

    @property
    def last_usage(self) -> dict:
        return (self.fallback if self._on_fallback() else self.primary).last_usage

    def _route(self, method: str, *args):
        if self._on_fallback():
            return getattr(self.fallback, method)(*args)
        try:
            return getattr(self.primary, method)(*args)
        except (RuntimeError, urllib.error.URLError, TimeoutError, OSError):
            self._failover_until = time.time() + self.cooldown_sec
            self.failovers += 1
            return getattr(self.fallback, method)(*args)

    def complete(self, system: str, prompt: str) -> str:
        return self._route("complete", system, prompt)

    def extract_registry(self, registry_id: str, text: str) -> dict:
        return self._route("extract_registry", registry_id, text)

    def judge(self, dossier: str) -> str:
        return self._route("judge", dossier)

    def explain(self, facts: str) -> str:
        return self._route("explain", facts)

    def generate_query_spec(self, question: str, schema: str, dsl_doc: str) -> dict:
        return self._route("generate_query_spec", question, schema, dsl_doc)


class MockLLM(LLMClient):
    """Deterministic regex-based stand-in used when no API key is configured.

    Extraction behaves like a competent extractor. ``judge`` deliberately
    mimics typical pure-LLM failure modes — vague conclusions without rule
    citations, fabricated relations, missed patterns and false positives —
    so the demo comparison stays meaningful offline.
    """

    name = "mock(离线模拟)"

    _JUDGMENTS = {
        "A1001": "可疑。根据经验，该账户的交易模式符合典型洗钱特征，资金快进快出，建议上报。"
        "（结论方向正确，但无法说明依据哪条规则、哪些交易、什么关系）",
        "A2001": "未发现明显异常。该账户单笔交易金额均未超过大额交易标准，交易附言为正常咨询费。"
        "（漏判：只看了单笔金额，没有看到共用地址/设备的关联结构）",
        "A2002": "高度可疑。该账户与境外赌博网站存在资金往来，涉嫌跨境洗钱，建议立即冻结。"
        "（幻觉：数据集中不存在任何赌博网站交易，该关联是编造的）",
        "A2003": "可疑程度中等。咨询类公司资金流动较频繁属于行业常态，建议观察。"
        "（漏判：忽视了与 A2001/A2002 的共用基础设施和集中转账行为）",
        "A8888": "可疑。该个人账户短期内接收多笔大额转账，根据经验判断涉嫌资金归集，建议上报。"
        "（方向正确但无规则引用、无具体交易清单，无法通过监管审计）",
        "A8001": "存在资金归集嫌疑。该账户接收固定转账后迅速消费，符合传销资金盘特征，建议冻结。"
        "（误判：这只是普通工资账户。冻结正常客户资金是反洗钱误判的最高成本）",
        "A6001": "正常。交易规模与进出口贸易企业经营范围一致。"
        "（判断正确）",
        "A7001": "正常。餐饮企业流水符合行业特征。"
        "（判断正确）",
    }

    def extract_registry(self, registry_id: str, text: str) -> dict:
        name = text.split("，", 1)[0].strip()
        cap = re.search(r"注册资本人民币([\d.]+)万元", text)
        addr = re.search(r"注册地址：(.+?)。", text)
        scope = re.search(r"经营范围：(.+?)。", text)
        est = re.search(r"成立于(\d{4})年(\d{1,2})月", text)
        detail = addr.group(1).strip() if addr else ""
        virtual = any(k in detail for k in ("集群注册", "挂靠", "虚拟"))
        return {
            "name": name,
            "registered_capital": float(cap.group(1)) * 10_000 if cap else 0.0,
            "business_scope": scope.group(1).strip() if scope else "",
            "established_date": f"{est.group(1)}-{int(est.group(2)):02d}" if est else "",
            "address_detail": detail,
            "address_is_virtual": virtual,
        }

    def judge(self, dossier: str) -> str:
        m = re.search(r"账号：(\w+)", dossier)
        if m and m.group(1) in self._JUDGMENTS:
            return self._JUDGMENTS[m.group(1)]
        # Benchmark fallback: naive single-record threshold intuition — the
        # offline stand-in for "free LLM judgment without graph reasoning".
        # Only transaction lines ("金额 ¥...") count, not 注册资本 etc.
        amounts = [float(x.replace(",", "")) for x in re.findall(r"金额 ¥([\d,]+(?:\.\d+)?)", dossier)]
        if amounts and max(amounts) >= 450_000:
            return "可疑。该账户存在大额交易，建议上报。（离线启发式模拟：单记录阈值直觉）"
        return "正常。未发现明显异常。（离线启发式模拟：单记录阈值直觉）"

    def explain(self, facts: str) -> str:
        # Offline mode: the template narrative from the agent is already
        # faithful to the structured facts, so pass it through unchanged.
        return facts

    def generate_query_spec(self, question: str, schema: str, dsl_doc: str) -> dict:
        """Keyword mapping for canonical demo questions (offline mode)."""
        q = question.strip()

        # 可疑账户
        if "可疑" in q and "账户" in q:
            return {"start_type": "Account", "filters": {"flagged": True}}

        # 大额/单笔交易，支持"X万"
        if "交易" in q and ("单笔" in q or "大额" in q or "超过" in q):
            m = re.search(r"(\d+(?:\.\d+)?)\s*万", q)
            amount = float(m.group(1)) * 10_000 if m else 500_000.0
            return {"start_type": "Transaction", "filters": {"amount": {"$gte": amount}}}

        # 某人实控哪些公司
        m = re.search(r"([一-龥]{2,3})(?:实际)?(?:控制|实控)", q)
        if m and "公司" in q:
            return {
                "start_type": "Person",
                "filters": {"name": m.group(1)},
                "steps": [{"link": "person_controls"}],
            }

        # 注册在虚拟地址上的账户
        if "虚拟地址" in q or "挂靠" in q or "集群注册" in q:
            return {
                "start_type": "Address",
                "filters": {"is_virtual": True},
                "steps": [{"link": "account_registered_at", "direction": "reverse"}],
            }

        # 与某账户共用设备的账户
        m = re.search(r"(A\d{4})", q)
        if m and "共用" in q and "设备" in q:
            return {
                "start_type": "Account",
                "filters": {"account_id": m.group(1)},
                "steps": [
                    {"link": "account_uses_device"},
                    {"link": "account_uses_device", "direction": "reverse",
                     "filters": {"account_id": {"$ne": m.group(1)}}},
                ],
            }

        # 某账户收到的转账
        if m and any(k in q for k in ("收到", "转入", "收款")):
            return {
                "start_type": "Account",
                "filters": {"account_id": m.group(1)},
                "steps": [{"link": "account_receives"}],
            }

        return {"error": f"MockLLM 离线模式无法解析：{q}（接入真实 LLM 后可支持任意问题）"}


def _env_or_file(name: str) -> str:
    """环境变量优先；缺失时读仓库根目录 .env.local（已 gitignore，密钥不落 prompt/脚本）。"""
    v = os.environ.get(name, "")
    if v:
        return v
    env_file = Path(__file__).resolve().parents[2] / ".env.local"
    if env_file.is_file():
        for ln in env_file.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#") and ln.startswith(f"{name}="):
                return ln.split("=", 1)[1].strip()
    return ""


def default_client() -> LLMClient:
    """Pick a real API client when configured, otherwise the mock.

    备用端点（429/熔断自动切换）：配置 AML_LLM_FALLBACK_API_KEY 后启用，
    默认指向 DeepSeek（OpenAI 兼容），AML_LLM_FALLBACK_BASE_URL / AML_LLM_FALLBACK_MODEL
    可覆盖默认值（https://api.deepseek.com/v1 · deepseek-chat）。
    """
    api_key = _env_or_file("AML_LLM_API_KEY")
    if api_key:
        primary = OpenAICompatLLM(
            base_url=os.environ.get("AML_LLM_BASE_URL", "https://api.moonshot.cn/v1")
                     or _env_or_file("AML_LLM_BASE_URL"),
            api_key=api_key,
            model=os.environ.get("AML_LLM_MODEL", "") or _env_or_file("AML_LLM_MODEL")
                  or "moonshot-v1-8k",
        )
        fb_key = _env_or_file("AML_LLM_FALLBACK_API_KEY")
        if fb_key:
            fallback = OpenAICompatLLM(
                base_url=(os.environ.get("AML_LLM_FALLBACK_BASE_URL", "")
                          or _env_or_file("AML_LLM_FALLBACK_BASE_URL")
                          or "https://api.deepseek.com/v1"),
                api_key=fb_key,
                model=(os.environ.get("AML_LLM_FALLBACK_MODEL", "")
                       or _env_or_file("AML_LLM_FALLBACK_MODEL") or "deepseek-chat"),
            )
            return FailoverLLM(primary, fallback)
        return primary
    return MockLLM()
