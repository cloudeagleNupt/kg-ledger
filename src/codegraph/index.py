"""Hierarchical code-snippet index — the HNSW-inspired core, stdlib only.

Two hierarchy modes:

- **path mode** (full repos): repo → directory → file → snippet, the
  structure-defined hierarchy (zero extraction cost, from the file system).
- **cluster mode** (RepoBench-R pools, no per-snippet paths): root → content
  clusters (agglomerative over TF-IDF cosine) → snippets, the
  GraphRAG-style content-defined hierarchy.

Internal nodes carry centroid vectors. Retrieval arms:

- ``flat_search``: cosine over every snippet (everything-in-context baseline)
- ``hierarchical_search``: beam descent scoring only chosen subtrees
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

# 代码结构关键词：所有片段共享，对主题区分无贡献，过滤以防聚类塌缩
_CODE_STOPWORDS = frozenset(
    "def class return import from self none true false if else elif for while in is not and or "
    "as with try except finally raise pass break continue lambda yield await async new this "
    "the a an of to on at by for".split()
)


def _tokens(text: str, split_subtokens: bool = False) -> list[str]:
    """Tokenize code; ``split_subtokens`` additionally splits snake_case/camelCase
    identifiers (both the whole form and parts are kept) — closes the vocabulary
    gap between natural-language queries and code identifiers."""
    raw = _TOKEN_RE.findall(text)
    out: list[str] = []
    for tok in raw:
        low = tok.lower()
        if low in _CODE_STOPWORDS:
            continue
        out.append(low)
        if split_subtokens:
            for piece in _CAMEL_RE.sub("_", tok).split("_"):
                piece = piece.lower()
                if piece and piece not in _CODE_STOPWORDS and piece != low:
                    out.append(piece)
    return out


def _cosine(a, b) -> float:
    if not a or not b:
        return 0.0
    if isinstance(a, list):  # dense mode: numeric lists, no dict overhead
        dot = na = nb = 0.0
        for x, y in zip(a, b):
            dot += x * y
            na += x * x
            nb += y * y
        na, nb = math.sqrt(na), math.sqrt(nb)
        return dot / (na * nb) if na and nb else 0.0
    dot = 0.0
    for t, w in a.items():
        if t in b:
            dot += w * b[t]
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


class _Tfidf:
    def __init__(self, docs: list[str], split_subtokens: bool = False) -> None:
        self._split = split_subtokens
        self.tfs = [Counter(_tokens(d, split_subtokens)) for d in docs]
        self.df: Counter = Counter()
        for tf in self.tfs:
            self.df.update(tf.keys())
        self.n = len(docs)

    def vectorize(self, tf: Counter) -> dict[str, float]:
        total = sum(tf.values()) or 1
        return {t: (c / total) * math.log(1 + self.n / (1 + self.df[t]))
                for t, c in tf.items() if t in self.df}

    def docs_vectors(self) -> list[dict[str, float]]:
        return [self.vectorize(tf) for tf in self.tfs]

    def query(self, text: str) -> dict[str, float]:
        tf = Counter(_tokens(text, self._split))
        total = sum(tf.values()) or 1
        return {t: (c / total) * math.log(1 + self.n / (1 + self.df.get(t, 0)))
                for t, c in tf.items()}


def _centroid(vectors: list) -> object:
    if vectors and isinstance(vectors[0], list):  # dense
        n = len(vectors)
        return [sum(v[d] for v in vectors) / n for d in range(len(vectors[0]))]
    acc: dict[str, float] = defaultdict(float)
    for v in vectors:
        for t, w in v.items():
            acc[t] += w
    n = len(vectors) or 1
    return {t: w / n for t, w in acc.items()}


def _maxpool(vectors: list) -> object:
    """Per-term max across descendants: preserves distinctive rare terms that
    centroid-meaning drowns ('does this subtree contain a leaf about X')."""
    if vectors and isinstance(vectors[0], list):  # dense
        return [max(v[d] for v in vectors) for d in range(len(vectors[0]))]
    acc: dict[str, float] = {}
    for v in vectors:
        for t, w in v.items():
            if w > acc.get(t, 0.0):
                acc[t] = w
    return acc


@dataclass
class _Node:
    kind: str                     # repo / dir / file / cluster / snippet
    path: str
    children: list["_Node"] = field(default_factory=list)
    snippet_idx: int | None = None
    vector: dict[str, float] = field(default_factory=dict)


def _agglomerative(vectors: list, target_k: int) -> list[list[int]]:
    """Greedy average-linkage merge with a precomputed similarity matrix.

    The full pairwise matrix is computed ONCE (O(n²) cosines); all merges then
    read cached sims (average linkage via member-pair lookups) — no cosine is
    ever recomputed. This is what makes dense 384-dim vectors affordable.
    """

    n = len(vectors)
    sim = [[0.0] * n for _ in range(n)]
    for i in range(n):
        vi = vectors[i]
        for j in range(i + 1, n):
            s = _cosine(vi, vectors[j])
            sim[i][j] = sim[j][i] = s

    clusters: list[list[int]] = [[i] for i in range(n)]
    while len(clusters) > target_k:
        best: tuple[int, int] | None = None
        best_score = -1.0
        for i in range(len(clusters)):
            ci = clusters[i]
            for j in range(i + 1, len(clusters)):
                cj = clusters[j]
                total = 0.0
                for a in ci:
                    row = sim[a]
                    for b in cj:
                        total += row[b]
                s = total / (len(ci) * len(cj))
                if s > best_score:
                    best_score, best = s, (i, j)
        if best is None:
            break
        i, j = best
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    return clusters


class HierarchicalIndex:
    def __init__(self, snippets: list[str], paths: list[str] | None = None,
                 split_subtokens: bool = False) -> None:
        self.snippets = snippets
        self.paths = paths
        tfidf = _Tfidf(snippets, split_subtokens)
        self._tfidf = tfidf
        self.vectors = tfidf.docs_vectors()
        self.root = _Node("repo", "")
        if paths is not None:
            assert len(paths) == len(snippets)
            self._build_path_tree(paths)
        else:
            self._build_clusters()

    @classmethod
    def from_vectors(cls, snippets: list[str], vectors: list[dict[str, float]],
                     paths: list[str] | None = None) -> "HierarchicalIndex":
        """Dense-embedding mode: inject precomputed vectors (dim->weight dicts);
        queries must then be passed as pre-embedded dicts too."""
        idx = cls.__new__(cls)
        idx.snippets = snippets
        idx.paths = paths
        idx._tfidf = None
        idx.vectors = vectors
        idx.root = _Node("repo", "")
        if paths is not None:
            assert len(paths) == len(snippets)
            idx._build_path_tree(paths)
        else:
            idx._build_clusters()
        return idx.finalize()

    def _qvec(self, query):
        if isinstance(query, (dict, list)):
            return query  # 已嵌入的向量（dense 模式）
        if self._tfidf is None:
            raise ValueError("dense 模式下查询须先嵌入为向量")
        return self._tfidf.query(query)

    def _build_path_tree(self, paths: list[str]) -> None:
        for i, p in enumerate(paths):
            parts = [x for x in p.replace("\\", "/").split("/") if x]
            node = self.root
            for part in parts[:-1]:
                nxt = next((c for c in node.children if c.path == part and c.kind != "file"), None)
                if nxt is None:
                    nxt = _Node("dir", part)
                    node.children.append(nxt)
                node = nxt
            fname = parts[-1] if parts else p
            file_node = _Node("file", fname)
            node.children.append(file_node)
            file_node.children.append(_Node("snippet", fname, snippet_idx=i))
        self._densify(self.root)

    def _densify(self, node: _Node, max_children: int = 8) -> None:
        """结构平坦处补内容聚类：子节点过多的内部节点按内容再分簇。

        真实仓库的文件系统层级浅而平（多数单元挤在一个包目录），纯路径
        层级对检索几乎无引导；在过宽的目录/文件内做内容聚类补齐引导。
        """
        for c in node.children:
            self._densify(c, max_children)
        if len(node.children) > max_children and node.children[0].kind != "cluster":
            child_vecs = [c.vector for c in node.children]
            if any(child_vecs):  # centroids 已计算时可用；否则延后到 finalize
                k = max(2, int(math.sqrt(len(node.children))))
                groups = _agglomerative(child_vecs, k)
                new_children = []
                for gi, members in enumerate(groups):
                    cnode = _Node("cluster", f"{node.path}/c{gi}")
                    cnode.children = [node.children[m] for m in members]
                    new_children.append(cnode)
                node.children = new_children

    def _build_clusters(self) -> None:
        n = len(self.snippets)
        target = max(2, int(math.sqrt(n)))
        clusters = _agglomerative(self.vectors, target)
        for ci, members in enumerate(clusters):
            cnode = _Node("cluster", f"c{ci}")
            self.root.children.append(cnode)
            for i in members:
                cnode.children.append(_Node("snippet", f"s{i}", snippet_idx=i))

    def _compute_centroids(self, node: _Node) -> None:
        if node.kind == "snippet":
            node.vector = self.vectors[node.snippet_idx]
        else:
            for c in node.children:
                self._compute_centroids(c)
            node.vector = _maxpool([c.vector for c in node.children])

    def finalize(self) -> "HierarchicalIndex":
        self._compute_centroids(self.root)
        self._densify(self.root)          # 质心就绪后再补内容聚类
        self._compute_centroids(self.root)  # 聚类节点入树后重算质心
        return self

    # -- retrieval -----------------------------------------------------------

    def flat_search(self, query: str | dict[str, float], k: int = 10) -> tuple[list[int], int]:
        qv = self._qvec(query)
        scored = sorted(((i, _cosine(qv, v)) for i, v in enumerate(self.vectors)),
                        key=lambda x: -x[1])
        return [i for i, _ in scored[:k]], len(self.vectors)

    @staticmethod
    def _is_leaf_parent(node: _Node) -> bool:
        return bool(node.children) and all(c.kind == "snippet" for c in node.children)

    def descent_choices(self, query: str | dict[str, float], beam: int = 3) -> tuple[set[int], int]:
        """Stage-1 navigation: which snippet ids the descent selects (the pruning set).
        Returns (chosen snippet ids, nodes scored during descent)."""
        qv = self._qvec(query)
        scored_nodes = 1
        frontier = [self.root]
        chosen: set[int] = set()
        while frontier:
            candidates = [c for n in frontier for c in n.children]
            if not candidates:
                break
            scored = sorted(candidates, key=lambda c: -_cosine(qv, c.vector))
            scored_nodes += len(scored)
            top = scored[:beam]
            leaf_parents = [c for c in top if self._is_leaf_parent(c)]
            for lp in leaf_parents:
                chosen.update(s.snippet_idx for s in lp.children)
            frontier = [c for c in top if not self._is_leaf_parent(c)]
            if leaf_parents:
                break
        return chosen, scored_nodes

    def hierarchical_search(self, query: str | dict[str, float], k: int = 10, beam: int = 3) -> tuple[list[int], int]:
        qv = self._qvec(query)
        chosen, scored_nodes = self.descent_choices(query, beam)
        scored = sorted(((i, _cosine(qv, self.vectors[i])) for i in chosen),
                        key=lambda x: -x[1])
        scored_nodes += len(chosen)
        return [i for i, _ in scored[:k]], scored_nodes
