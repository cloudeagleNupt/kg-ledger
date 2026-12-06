import unittest

import _bootstrap  # noqa: F401

from codegraph.eval_retrieval import descent_coverage, evaluate
from codegraph.index import HierarchicalIndex
from codegraph.repobench import RetrievalSample

_SNIPPETS = [
    "def calculate_tax(income, rate): return income * rate",
    "class DatabaseConnection: def connect(self, host, port): self.db = open(host)",
    "import numpy as np\ndef normalize(vec): return vec / np.linalg.norm(vec)",
    "def render_template(name, context): return engine.render(name, context)",
    "class UserModel: name = Column(String); email = Column(String)",
    "def fetch_url(url, timeout=30): return requests.get(url, timeout=timeout)",
]

# 24 条、4 个主题的池：主题内共享词元（真实代码的特征），层级下潜只评一个子树
_TOPICS = [
    ("tax", ["def calculate_tax(income, rate): tax = income * rate; return tax",
             "def compute_vat(price, percent): tax = price * percent; return tax",
             "class TaxReport: def total_tax(self): return self.tax",
             "def refund_tax(order): tax = -order.tax; return tax",
             "TAX_RATES = {'us': 0.07}; def rate_for(tax, region): return TAX_RATES[region]",
             "def tax_invoice_html(invoice): tax = invoice.tax; return tax"]),
    ("db", ["class DatabaseConnection: def connect(self, host, port): self.db = open(host)",
            "def execute_query(db, sql, params): return db.execute(sql, params)",
            "class Migration: def upgrade(self, db_schema): db_schema.apply()",
            "def create_engine(db_url): return Engine(db_url)",
            "class DbTransaction: def rollback(self, db): db.undo()",
            "def fetch_all(db_cursor): return db_cursor.fetchall()"]),
    ("web", ["def render_template(name, context): return http_render(name, context)",
             "class HttpRequest: method = 'GET'; path = '/'",
             "def http_route(path): def deco(fn): return fn; return deco",
             "class HttpResponse: status_code = 200",
             "def url_for(http_endpoint, **kw): return '/' + http_endpoint",
             "def http_json_response(data): return HttpResponse(data)"]),
    ("ml", ["import numpy as np\ndef tensor_normalize(tensor): return tensor / tensor.norm()",
            "def train_model(tensor_x, tensor_y, epochs=10): return model.fit(tensor_x, tensor_y)",
            "class TensorDataset: def __len__(self): return len(self.tensor_rows)",
            "def model_accuracy(model, tensor): return model.score(tensor)",
            "def load_model_checkpoint(path): model = read(path); return model",
            "def tensor_split(tensor, ratio): return tensor.split(ratio)"]),
]
_BIG_POOL = [s for _t, group in _TOPICS for s in group]


class TestIndex(unittest.TestCase):
    def test_flat_finds_relevant(self):
        idx = HierarchicalIndex(_SNIPPETS).finalize()
        ranked, scored = idx.flat_search("connect to database host port", k=2)
        self.assertEqual(ranked[0], 1)  # DatabaseConnection snippet
        self.assertEqual(scored, len(_SNIPPETS))

    def test_hierarchical_finds_relevant_with_less_work(self):
        # 路径模式（确定性结构分层）：下潜只评 db 目录的子树，必须少于全池
        paths = [f"{topic}/f{i}.py" for topic, group in _TOPICS for i, _s in enumerate(group)]
        idx = HierarchicalIndex(_BIG_POOL, paths).finalize()
        gold = _BIG_POOL.index("class DatabaseConnection: def connect(self, host, port): self.db = open(host)")
        ranked, scored = idx.hierarchical_search("connect to database host port", k=3, beam=1)
        self.assertIn(gold, ranked)
        _flat_ranked, flat_scored = idx.flat_search("connect to database host port", k=3)
        self.assertLess(scored, flat_scored)  # 只评了子树，未全池扫描

    def test_path_mode_hierarchy(self):
        paths = ["pkg/a/x.py", "pkg/a/y.py", "pkg/b/z.py"]
        idx = HierarchicalIndex(_SNIPPETS[:3], paths).finalize()
        # 树形：repo -> pkg -> {a, b} -> files -> snippets
        pkg = idx.root.children[0]
        self.assertEqual(pkg.path, "pkg")
        self.assertEqual(sorted(c.path for c in pkg.children), ["a", "b"])

    def test_empty_query_safe(self):
        idx = HierarchicalIndex(_SNIPPETS).finalize()
        ranked, _ = idx.flat_search("", k=3)
        self.assertEqual(len(ranked), 3)  # 全零分也返回稳定结果

    def test_descent_coverage_metric(self):
        idx = HierarchicalIndex(_BIG_POOL).finalize()
        gold = 6  # db 主题第一条
        q = "connect to database host port"
        cov = descent_coverage(idx, [(q, gold)], beam=3)
        self.assertIn(cov, (0.0, 1.0))  # 定义域正确

    def test_from_vectors_dense_mode(self):
        # 注入预计算向量（模拟嵌入），查询也用向量
        vectors = []
        for i, s in enumerate(_SNIPPETS):
            v = {f"d{j}": float((i + j) % 7) / 7 for j in range(8)}
            vectors.append(v)
        idx = HierarchicalIndex.from_vectors(_SNIPPETS, vectors)
        ranked, scored = idx.flat_search(vectors[1], k=2)
        self.assertEqual(ranked[0], 1)  # 自身最相似
        with self.assertRaises(ValueError):
            idx.flat_search("text query in dense mode", k=1)  # 文本查询应报错


class TestEvalHarness(unittest.TestCase):
    def test_evaluate_synthetic(self):
        gold_db = _BIG_POOL.index("class DatabaseConnection: def connect(self, host, port): self.db = open(host)")
        gold_ml = _BIG_POOL.index("import numpy as np\ndef tensor_normalize(tensor): return tensor / tensor.norm()")
        samples = [
            RetrievalSample(
                repo_name="demo", file_path="app/main.py",
                context=_BIG_POOL, gold_snippet_index=gold_db,
                import_statement="from db import DatabaseConnection",
                code="conn = DatabaseConnection().connect", next_line="(host, port)",
            ),
            RetrievalSample(
                repo_name="demo", file_path="app/vec.py",
                context=_BIG_POOL, gold_snippet_index=gold_ml,
                import_statement="import numpy as np",
                code="normalized = normalize", next_line="(vec)",
            ),
        ]
        r = evaluate(samples)
        self.assertEqual(r["flat"]["n"], 2)
        self.assertEqual(r["flat"]["recall@1"], 1.0)
        self.assertIn("hierarchical", r)
        # 聚类模式在小玩具池上不保证剪枝（真实池见真实数据评测）；
        # 此处只验证层级臂能正常运行并产出结果
        self.assertEqual(r["hierarchical"]["n"], 2)
        self.assertGreater(r["hierarchical"]["nodes_scored_mean"], 0)


if __name__ == "__main__":
    unittest.main()
