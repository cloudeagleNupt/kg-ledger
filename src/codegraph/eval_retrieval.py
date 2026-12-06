"""RepoBench-R retrieval evaluation: hierarchical vs flat.

Per sample: pool = context snippets; query = import_statement + code;
gold = context[golden_snippet_index]. Metrics: recall@k, MRR, and
nodes-scored (the cost proxy — how much of the pool was actually touched).
"""

from dataclasses import dataclass, field

from codegraph.index import HierarchicalIndex
from codegraph.repobench import RetrievalSample


@dataclass
class EvalResult:
    n: int = 0
    hits: dict[int, int] = field(default_factory=lambda: {1: 0, 5: 0, 10: 0})
    mrr: float = 0.0
    nodes_scored: int = 0

    def add(self, ranked: list[int], gold: int, scored: int) -> None:
        self.n += 1
        self.nodes_scored += scored
        for k in self.hits:
            if gold in ranked[:k]:
                self.hits[k] += 1
        self.mrr += next((1.0 / (i + 1) for i, r in enumerate(ranked) if r == gold), 0.0)

    def summary(self, pool_mean: float) -> dict:
        return {
            "n": self.n,
            "recall@1": round(self.hits[1] / self.n, 4) if self.n else 0,
            "recall@5": round(self.hits[5] / self.n, 4) if self.n else 0,
            "recall@10": round(self.hits[10] / self.n, 4) if self.n else 0,
            "mrr": round(self.mrr / self.n, 4) if self.n else 0,
            "nodes_scored_mean": round(self.nodes_scored / self.n, 1) if self.n else 0,
            "pool_coverage": round(self.nodes_scored / self.n / pool_mean, 3) if self.n and pool_mean else 0,
        }


def descent_coverage(idx: HierarchicalIndex, queries: list[tuple[str, int]], beam: int = 3) -> float:
    """下潜覆盖率：金标准在下潜选中子树内的查询占比。

    分层召回 = 下潜覆盖率 × 终排命中率；覆盖率是召回的天花板，
    也是"导航 vs 排序"故障定位的分解指标。
    """
    if not queries:
        return 0.0
    hits = sum(1 for q, gold in queries if gold in idx.descent_choices(q, beam=beam)[0])
    return hits / len(queries)


def evaluate(samples: list[RetrievalSample], beam: int = 3) -> dict:
    flat, hier = EvalResult(), EvalResult()
    pool_sizes = []
    for s in samples:
        idx = HierarchicalIndex(s.context).finalize()
        q = (s.import_statement + "\n" + s.code).strip()
        pool_sizes.append(len(s.context))
        ranked, scored = idx.flat_search(q, k=10)
        flat.add(ranked, s.gold_snippet_index, scored)
        ranked, scored = idx.hierarchical_search(q, k=10, beam=beam)
        hier.add(ranked, s.gold_snippet_index, scored)
    pool_mean = sum(pool_sizes) / len(pool_sizes) if pool_sizes else 0
    return {
        "flat": flat.summary(pool_mean),
        "hierarchical": hier.summary(pool_mean),
        "pool_size_mean": round(pool_mean, 1),
        "beam": beam,
    }
