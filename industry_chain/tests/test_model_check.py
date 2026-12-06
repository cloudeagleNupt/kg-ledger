"""形式化模型检查挂基线（方法二 TLA 等价的长期价值）：
对 ResearchTask 状态机做 BFS 穷尽状态空间探索，8 条安全不变量必须全部成立。
每次状态机/审核闭环改动后跑本测试，防回归。
"""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "formal"))

import model_check as mc

# 瞬态（build/run 原子步内部，不作为稳定节点驻留——research.py 注记）
_TRANSIENT = {"CONTEXT_READY", "RUNNING", "WAITING_DATA"}


class TestModelCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mc.violations.clear()
        mc.visited_states.clear()
        mc.fired.clear()
        mc.explored = 0
        cls.seen = mc.bfs()

    def test_no_invariant_violations(self):
        """I1-I8 安全不变量全部成立（0 违反）。"""
        self.assertEqual(mc.violations, [])

    def test_reachability_no_dead_states(self):
        """非瞬态全部可达——状态表无冗余死状态。"""
        expect = set(mc.ALL_STATES) - _TRANSIENT
        self.assertTrue(expect <= mc.visited_states,
                        f"不可达: {expect - mc.visited_states}")

    def test_terminal_states_reached(self):
        """三个终态都实际走过（审核闭环完整覆盖）。"""
        self.assertTrue({"SUCCEEDED", "CANCELLED", "IGNORED"} <= mc.visited_states)


if __name__ == "__main__":
    unittest.main()
