import json
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401

from icg.ontology_def import build_ontology
from aml.llm import MockLLM
from icg.pipeline import DailyPipeline
from icg.seed_data import load_seed

_TENDER = """# 测试：华天科技封装测试产能扩建集中采购招标
2026年9月27日，华天科技发布封装测试产能扩建项目集中采购招标公告，
采购内容为封装测试设备，预算金额 12.6 亿元。
"""

_PROSPECTUS = """# 测试：无锡芯刻半导体设备有限公司招股说明书（上会稿）
2026年9月27日，无锡芯刻半导体设备有限公司披露招股说明书（上会稿）。
公司主营业务为封装测试设备的研发、生产与销售。
"""

_EARNINGS = """# 测试：中际旭创发布业绩预告
2026年9月27日快讯：中际旭创发布三季度业绩预告，800G 光模块出货量超出市场预期，
预计前三季度净利润同比增长 65%。
"""


class TestEventDedup(unittest.TestCase):
    """同事件不同渠道版本（公司名前缀 / 海外监管公告前缀）只入库一次。

    案例：兆易创新回购进展、三环/立讯回购进展曾重复入库并重复产生判断与回测。
    """

    _V1 = """# 兆易创新：关于以集中竞价交易方式回购A股股份的进展公告
2026年10月8日，兆易创新发布回购进展公告。
"""
    _V2 = """# 关于以集中竞价交易方式回购A股股份的进展公告
2026年10月8日，兆易创新发布回购进展公告。
"""
    _V3 = """# 兆易创新：海外监管公告 - 关于以集中竞价交易方式回购A股股份的进展公告
2026年10月8日，兆易创新发布回购进展公告。
"""
    _V4_OTHER = """# 中际旭创：关于以集中竞价交易方式回购A股股份的进展公告
2026年10月8日，中际旭创发布回购进展公告。
"""

    def test_duplicate_event_ingested_once(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            for i, txt in enumerate((self._V1, self._V2, self._V3)):
                (d / "pending" / f"e{i}.md").write_text(txt, encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.ingest_events(d)
            self.assertEqual(pipe.store.count("Event"), 1)

    def test_same_title_different_company_not_deduped(self):
        """不同公司同日同标题公告不是重复（判重键含公司集合）。"""
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "a.md").write_text(self._V1, encoding="utf-8")
            (d / "pending" / "b.md").write_text(self._V4_OTHER, encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.ingest_events(d)
            self.assertEqual(pipe.store.count("Event"), 2)


class TestConflictDowngrade(unittest.TestCase):
    """同公司同批次方向冲突：传导臂降级为中性观察项（案例：10-30 示例新材多空同存）。"""

    _E1 = """# 海光信息发布业绩预告
2026年10月28日快讯：海光信息发布业绩预告，预计净利润同比增长 80%。
"""
    _E2 = """# 寒武纪发布业绩预告
2026年10月28日快讯：寒武纪发布业绩预告，预计净利润同比下降 60%。
"""

    def test_transmit_arm_downgraded_on_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "e1.md").write_text(self._E1, encoding="utf-8")
            (d / "pending" / "e2.md").write_text(self._E2, encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.run(d)
            s = pipe.store
            dirs = {}
            for p in s.search("Prediction"):
                dirs.setdefault(p.properties["company_id"], set()).add(p.properties["direction"])
            # 海光：自身利好 + 寒武纪传导利空 → 利空被降级，不得与利好并存
            self.assertIn("利好", dirs.get("S688041", set()))
            self.assertNotIn("利空", dirs.get("S688041", set()))
            # 寒武纪：自身利空 + 海光传导利好 → 利好被降级
            self.assertIn("利空", dirs.get("S688256", set()))
            self.assertNotIn("利好", dirs.get("S688256", set()))


class TestAlerts(unittest.TestCase):
    """触发线即时告警：今日入库质押事件即时告警；普通事件静默。"""

    def test_pledge_event_triggers_alert(self):
        from datetime import datetime
        from icg.alerts import ALERTS_DIR, check_pledge_events
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            day = datetime.now().strftime("%Y-%m-%d")
            (d / "pending" / "pledge.md").write_text(
                f"# 示例新材：关于控股股东部分股份质押的公告\n{day[:4]}年{int(day[5:7])}月{int(day[8:10])}日，示例新材发布质押公告。\n",
                encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.ingest_events(d)
            before = set(ALERTS_DIR.glob("*_pledge_watch.md")) if ALERTS_DIR.is_dir() else set()
            alerts = check_pledge_events(pipe.store)
            self.assertTrue(alerts, "今日质押事件应触发告警")
            self.assertTrue(alerts[0].is_file())

    def test_normal_event_no_alert(self):
        from icg.alerts import check_pledge_events
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "e.md").write_text(
                "# 华天科技封装测试产能扩建集中采购招标\n2026年9月27日，华天科技发布招标，预算 12.6 亿元。\n",
                encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.ingest_events(d)
            self.assertEqual(check_pledge_events(pipe.store), [])

    def test_checklist_transition_alert(self):
        from icg.alerts import check_checklist_transitions
        with tempfile.TemporaryDirectory() as td:
            ck = Path(td) / "ck.md"
            snap = Path(td) / "snap.json"
            ck.write_text("| 1 | 扩产推进 | 信号 | 反证 | ⏳ 待观察 | |\n", encoding="utf-8")
            first = check_checklist_transitions(ck, snap)  # 首次建快照不告警
            self.assertEqual(first, [])
            ck.write_text("| 1 | 扩产推进 | 信号 | 反证 | ✅ 已证实 | |\n", encoding="utf-8")
            alerts = check_checklist_transitions(ck, snap)
            self.assertEqual(len(alerts), 1)  # ⏳→✅ 迁移应告警一次
            alerts2 = check_checklist_transitions(ck, snap)
            self.assertEqual(alerts2, [])  # 无新迁移不再告警


class TestResearchService(unittest.TestCase):
    """研究服务骨架：状态机、幂等、非法迁移拦截、异常分支。"""

    def setUp(self):
        from icg.research import ResearchTaskStore
        self.s = ResearchTaskStore(":memory:")

    def test_main_flow_and_history(self):
        self.assertTrue(self.s.create("RT-1", "tr-1", "EV-1", "S000636", "2026Q3"))
        self.assertFalse(self.s.create("RT-1", "tr-1", "EV-1", "S000636", "2026Q3"))  # 幂等
        for st in ("TASK_CREATED", "CONTEXT_READY", "RUNNING", "WAITING_REVIEW", "SUCCEEDED"):
            self.assertTrue(self.s.transition("RT-1", st), f"迁移到 {st} 应成功")
        t = self.s.get("RT-1")
        self.assertEqual(t["status"], "SUCCEEDED")
        self.assertEqual(len(json.loads(t["history"])), 6)  # 创建+5次迁移

    def test_waiting_data_branch(self):
        self.s.create("RT-2", "tr-2", "EV-2", "S001378", "2026Q3")
        self.s.transition("RT-2", "TASK_CREATED")
        self.assertTrue(self.s.transition("RT-2", "WAITING_DATA", "指标缺失"))
        self.assertTrue(self.s.transition("RT-2", "CONTEXT_READY", "补齐后恢复"))

    def test_illegal_transition_rejected(self):
        self.s.create("RT-3", "tr-3", "EV-3", "S999806", "2026Q3")
        self.assertFalse(self.s.transition("RT-3", "SUCCEEDED"))  # RECEIVED 不能直接成功
        self.assertFalse(self.s.transition("RT-3", "RUNNING"))
        self.assertFalse(self.s.transition("RT-NOEXIST", "TASK_CREATED"))


class TestContextBuilder(unittest.TestCase):
    """WP3 上下文构建：bundle 固化、状态迁移、WAITING_DATA 分支。"""

    def test_bundle_built_and_persisted(self):
        from icg.research import ContextBuilder, ResearchTaskStore
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "ev.md").write_text(_EARNINGS, encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            pipe.run(d)
            ev = pipe.store.search("Event")[0]
            ts = ResearchTaskStore(":memory:")
            ts.create("RT-1", "tr-1", ev.instance_id, "S300308", "2026Q3")
            cb = ContextBuilder(pipe.store, ts)
            bundle = cb.build("RT-1")
            self.assertIsNotNone(bundle)
            self.assertEqual(bundle["announcement"]["event_id"], ev.instance_id)
            self.assertEqual(ts.get("RT-1")["status"], "CONTEXT_READY")
            self.assertEqual(cb.get_bundle("RT-1")["task_id"], "RT-1")  # 固化可取
            self.assertIn("data_cutoff", bundle)
            self.assertIn("source_version", bundle)

    def test_missing_event_goes_waiting_data(self):
        from icg.research import ContextBuilder, ResearchTaskStore
        pipe = DailyPipeline(llm=MockLLM())
        ts = ResearchTaskStore(":memory:")
        ts.create("RT-2", "tr-2", "EV-NOEXIST", "S300308", "2026Q3")
        cb = ContextBuilder(pipe.store, ts)
        self.assertIsNone(cb.build("RT-2"))
        self.assertEqual(ts.get("RT-2")["status"], "WAITING_DATA")


class TestEarningsWorkflow(unittest.TestCase):
    """WP4 固定财报工作流：四节简报、确定性计算、校验拦截、状态迁移。"""

    def _pipe(self, td):
        d = Path(td)
        (d / "pending").mkdir()
        (d / "pending" / "ev.md").write_text(_EARNINGS, encoding="utf-8")
        pipe = DailyPipeline(llm=MockLLM())
        pipe.run(d)
        return pipe

    def test_workflow_produces_brief(self):
        from icg.research import ContextBuilder, EarningsWorkflow, ResearchTaskStore, compute_metrics
        with tempfile.TemporaryDirectory() as td:
            pipe = self._pipe(td)
            ev = pipe.store.search("Event")[0]
            ts = ResearchTaskStore(":memory:")
            ts.create("RT-1", "tr-1", ev.instance_id, "S300308", "2026Q3")
            wf = EarningsWorkflow(pipe.store, ts, ContextBuilder(pipe.store, ts), llm=None)
            brief = wf.run("RT-1")
            self.assertIsNotNone(brief)
            for sec in ("事实（FACT", "计算（CALCULATION", "推断（INFERENCE", "校验结果"):
                self.assertIn(sec, brief)
            self.assertIn("status: 待审核", brief)
            self.assertEqual(ts.get("RT-1")["status"], "WAITING_REVIEW")
            self.assertEqual(wf.get_artifact("RT-1"), brief)  # 产物已持久化
            # 确定性计算来自摘要文本，不经模型
            m = compute_metrics({"announcement": {"summary": ev.properties["summary"]}})
            self.assertTrue(m)

    def test_validation_blocks_wrong_number(self):
        from icg.research import _numbers_in, _validate_numbers
        known = [24.83, 0.6694, 10.9, 47.86]
        ok = _validate_numbers("营收增长 10.9%，净利增长 47.86%", known)
        self.assertEqual(ok, [])
        bad = _validate_numbers("营收增长 50%", known)
        self.assertTrue(bad, "编造数字必须被校验拦截")


class TestReviewLoop(unittest.TestCase):
    """WP5 审核闭环：三态审核、状态联动、版本保留、非法状态拦截。"""

    def _setup(self):
        from icg.research import (ContextBuilder, EarningsWorkflow,
                                  ResearchTaskStore, ReviewService)
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        (d / "pending").mkdir()
        (d / "pending" / "ev.md").write_text(_EARNINGS, encoding="utf-8")
        pipe = DailyPipeline(llm=MockLLM())
        pipe.run(d)
        ev = pipe.store.search("Event")[0]
        ts = ResearchTaskStore(":memory:")
        ts.create("RT-1", "tr-1", ev.instance_id, "S300308", "2026Q3")
        wf = EarningsWorkflow(pipe.store, ts, ContextBuilder(pipe.store, ts), llm=None)
        wf.run("RT-1")
        return td, ts, wf, ReviewService(ts, wf)

    def test_approve_closes_loop(self):
        td, ts, wf, rs = self._setup()
        self.assertEqual(ts.get("RT-1")["status"], "WAITING_REVIEW")
        self.assertTrue(rs.submit("RT-1", "通过", reviewer="tester", comment="数字核对无误"))
        self.assertEqual(ts.get("RT-1")["status"], "SUCCEEDED")
        recs = rs.records("RT-1")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["verdict"], "通过")
        td.cleanup()

    def test_revise_and_reject_paths(self):
        td, ts, wf, rs = self._setup()
        # 修改后通过：版本升 2，原稿保留
        revised = wf.get_artifact("RT-1") + "\n（修订：补充单位口径说明）\n"
        self.assertTrue(rs.submit("RT-1", "修改后通过", reviewer="t", revised_content=revised))
        self.assertEqual(ts.get("RT-1")["status"], "SUCCEEDED")
        self.assertIsNotNone(wf.get_artifact("RT-1", version=1))  # 原稿仍在
        self.assertIsNotNone(wf.get_artifact("RT-1", version=2))  # 修改稿并存
        td.cleanup()
        # 驳回路径
        td2, ts2, wf2, rs2 = self._setup()
        self.assertTrue(rs2.submit("RT-1", "驳回", reviewer="t", comment="证据不足"))
        self.assertEqual(ts2.get("RT-1")["status"], "CANCELLED")
        self.assertIsNotNone(wf2.get_artifact("RT-1"))  # 驳回后产物保留
        td2.cleanup()

    def test_submit_only_in_review_state(self):
        from icg.research import ResearchTaskStore, ReviewService
        ts = ResearchTaskStore(":memory:")
        ts.create("RT-X", "tr", "EV-X", "S1", "2026Q3")
        rs = ReviewService(ts, None)
        self.assertFalse(rs.submit("RT-X", "通过"))      # 未到 WAITING_REVIEW
        self.assertFalse(rs.submit("RT-X", "乱写", ))    # 非法结论


class TestDualHorizonBacktest(unittest.TestCase):
    """T+1 与 T+5 双窗口回测：同一判断产出两条不同 horizon 的回测记录。"""

    def test_t1_and_t5_backtests(self):
        from datetime import datetime, timedelta
        day0 = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        cn_date = f"{day0[:4]}年{int(day0[5:7])}月{int(day0[8:10])}日"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "earn.md").write_text(
                f"# 中际旭创发布业绩预告\n{cn_date}快讯：中际旭创发布业绩预告，"
                "预计净利润同比增长 65%。\n", encoding="utf-8")
            rows = ["date,ticker,pct_change"]
            for i in range(1, 7):
                dd = (datetime.strptime(day0, "%Y-%m-%d") + timedelta(days=i)).strftime("%Y-%m-%d")
                rows.append(f"{dd},300308,1.0")
            prices = d / "prices.csv"
            prices.write_text("\n".join(rows), encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            result = pipe.run(d, prices)
            self.assertTrue(result.predictions)
            bts = [b for b in pipe.store.search("BacktestResult")]
            horizons = sorted(b.properties.get("horizon") or "" for b in bts)
            self.assertEqual(horizons, ["T+1", "T+5"])
            days = sorted(b.properties["evaluated_at"] for b in bts)
            self.assertEqual((datetime.strptime(days[1], "%Y-%m-%d")
                              - datetime.strptime(days[0], "%Y-%m-%d")).days, 4)


def _write_events(d: Path):
    (d / "pending").mkdir(parents=True)
    (d / "pending" / "t1-tender.md").write_text(_TENDER, encoding="utf-8")
    (d / "pending" / "t2-prospectus.md").write_text(_PROSPECTUS, encoding="utf-8")
    (d / "pending" / "t3-earnings.md").write_text(_EARNINGS, encoding="utf-8")


class TestOntology(unittest.TestCase):
    def test_valid(self):
        o = build_ontology()
        self.assertEqual(o.validate_ontology(), [])
        self.assertEqual(len(o.object_types), 6)
        self.assertEqual(len(o.link_types), 10)
        self.assertEqual(len(o.action_types), 3)

    def test_prediction_requires_rules(self):
        at = build_ontology().action_types["RecordPrediction"]
        base = {"prediction_id": "P", "event_id": "E", "company_id": "C",
                "direction": "利好", "horizon": "T+1", "created_at": "2026-09-27"}
        self.assertFalse(at.validate({**base, "rule_ids": " "}).valid)
        self.assertTrue(at.validate({**base, "rule_ids": "R1"}).valid)


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.events_dir = Path(cls.tmp.name) / "events"
        _write_events(cls.events_dir)
        cls.pipe = DailyPipeline(llm=MockLLM())
        cls.result = cls.pipe.run(cls.events_dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_seed_graph(self):
        s = self.pipe.store
        # 25 家种子 + 1 家招股书事件抽取出的链外公司（NEW-）
        self.assertEqual(s.count("Company"), 26)
        self.assertEqual(s.count("Component"), 10)
        self.assertIn("C-ASIC", [c.instance_id for c in s.get_linked("S688041", "produces")])

    def test_events_ingested(self):
        self.assertEqual(len(self.result.events), 3)
        s = self.pipe.store
        self.assertEqual(s.count("Event"), 3)
        self.assertEqual(s.count("Tender"), 1)
        # 招标文件创建了 Tender 并关联招标方
        tender = s.search("Tender")[0]
        self.assertAlmostEqual(tender.properties["amount_yi"], 12.6)
        self.assertEqual(
            [c.instance_id for c in s.get_linked(tender.instance_id, "tender_issued_by")],
            ["S002185"],
        )
        # 招股书事件创建了链外公司
        self.assertTrue(any(not c.properties.get("listed", True)
                            for c in s.search("Company") if c.instance_id.startswith("NEW-")))

    def test_rules_hit(self):
        by_rule = {}
        for h in self.result.hits:
            by_rule.setdefault(h.rule_id, []).append(h)
        # R1 直接冲击：招标的华天、财报的中际旭创、招股书的链外公司
        self.assertIn("S002185", [h.subject_id for h in by_rule["R1"]])
        self.assertIn("S300308", [h.subject_id for h in by_rule["R1"]])
        # R2 招标传导：招标方 + 供应商（设备商华海清科等按供货关系）
        r2_subjects = [h.subject_id for h in by_rule["R2"]]
        self.assertIn("S002185", r2_subjects)
        # R3 招股书：链外新玩家被识别，方向利空（在位者竞争）
        self.assertTrue(any(h.direction == "利空" for h in by_rule["R3"]))

    def test_predictions_with_rules_and_audit(self):
        self.assertTrue(self.result.predictions)
        s = self.pipe.store
        for pid in self.result.predictions:
            p = s.get(pid).properties
            self.assertTrue(p["rule_ids"].strip())
            self.assertIn(p["direction"], ("利好", "利空", "中性"))
            self.assertEqual(
                [c.instance_id for c in s.get_linked(pid, "prediction_on")], [p["company_id"]]
            )
        ok, n = self.result.audit.verify_chain()
        self.assertTrue(ok)
        self.assertGreaterEqual(n, 3 + len(self.result.predictions))

    def test_prediction_without_rules_rejected(self):
        r = self.pipe.executor.execute("RecordPrediction", {
            "prediction_id": "PR-X", "event_id": "E", "company_id": "C",
            "rule_ids": "", "direction": "利好", "horizon": "T+1",
            "narrative": "", "chain_path": "", "created_at": "2026-09-27",
        }, executed_by="t", executed_by_roles=["industry_analyst"])
        self.assertFalse(r.success)

    def test_events_moved_to_done(self):
        self.assertEqual(list((self.events_dir / "pending").glob("*.md")), [])
        self.assertEqual(len(list((self.events_dir / "done").glob("*.md"))), 3)

    def test_demo_events_never_backtested(self):
        """虚构演示事件（标题含示例/虚构）即使日期落在行情窗口内也不得回测。"""
        import tempfile as _tf
        with _tf.TemporaryDirectory() as td:
            d = Path(td)
            (d / "pending").mkdir()
            (d / "pending" / "demo-tender.md").write_text(
                "# 示例公告（虚构演示数据）：华天科技封装测试产能扩建集中采购招标\n\n"
                "2026年9月27日，华天科技发布封装测试设备集中采购招标，预算金额 12.6 亿元。\n",
                encoding="utf-8")
            prices = d / "prices.csv"
            prices.write_text("date,ticker,pct_change\n2026-09-28,002185,5.0\n", encoding="utf-8")
            pipe = DailyPipeline(llm=MockLLM())
            result = pipe.run(d, prices)
            # 有判断产生（R2 传导正常），但回测必须为零（演示数据）
            self.assertTrue(result.predictions)
            self.assertEqual(result.backtests, [])

    def test_tender_predictions_link_to_event(self):
        """R2 传导判断必须关联到 Event（而非裸 Tender），回测日期才取得到。"""
        s = self.pipe.store
        for pred in s.search("Prediction"):
            ev = s.get(pred.properties["event_id"])
            self.assertIsNotNone(ev, f"{pred.instance_id} 的 event_id 悬空")
            self.assertEqual(ev.object_type_id, "Event")


if __name__ == "__main__":
    unittest.main()
