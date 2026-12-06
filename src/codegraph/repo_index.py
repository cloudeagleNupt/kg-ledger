"""Full-repository index: stdlib `ast` extraction + path-mode hierarchy.

Each .py file's top-level functions/classes become snippet leaves; the
hierarchy is the file system itself (repo → package dirs → file → unit) —
zero extraction cost, deterministic, and the natural substrate for the
hierarchical-navigation cost story.
"""

import ast
from pathlib import Path

from codegraph.index import HierarchicalIndex


def extract_units(repo_dir: str | Path) -> tuple[list[str], list[str]]:
    """Return (snippets, paths) for all top-level functions/classes in .py files."""
    repo_dir = Path(repo_dir)
    snippets: list[str] = []
    paths: list[str] = []
    for py in sorted(repo_dir.rglob("*.py")):
        rel = py.relative_to(repo_dir).as_posix()
        try:
            src = py.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src)
        except (SyntaxError, ValueError):
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                seg = ast.get_source_segment(src, node)
                if seg:
                    snippets.append(seg)
                    paths.append(rel)
        # 没有顶层定义的模块也入库（模块级代码），保证召回面完整
        if not any(p == rel for p in paths):
            snippets.append(src[:4000])
            paths.append(rel)
    return snippets, paths


def build_repo_index(repo_dir: str | Path) -> HierarchicalIndex:
    snippets, paths = extract_units(repo_dir)
    return HierarchicalIndex(snippets, paths).finalize()
