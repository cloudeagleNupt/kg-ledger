"""RepoBench-R dataset loading (gzip+pickle, as shipped on the HF hub).

File layout (python_cfr.gz): {"test": {"easy": [...], "hard": [...]},
                              "train": {"easy": [...], "hard": [...]}}
Sample fields: repo_name, file_path, context (candidate snippet pool),
golden_snippet_index, import_statement, code, next_line.
"""

import gzip
import pickle
from dataclasses import dataclass
from pathlib import Path


@dataclass
class RetrievalSample:
    repo_name: str
    file_path: str
    context: list[str]          # candidate snippet pool from the repo
    gold_snippet_index: int     # which context snippet is the gold one
    import_statement: str
    code: str                   # current (to-be-completed) line
    next_line: str              # ground-truth next line


def load_samples(
    path: str | Path,
    split: str = "test",
    difficulty: str = "easy",
    limit: int | None = None,
) -> list[RetrievalSample]:
    obj = pickle.load(gzip.open(str(path), "rb"))
    records = obj[split][difficulty]
    samples = []
    for r in records:
        gold = r.get("golden_snippet_index", r.get("gold_snippet_index", r.get("gold_index")))
        samples.append(RetrievalSample(
            repo_name=r["repo_name"],
            file_path=r["file_path"],
            context=list(r["context"]),
            gold_snippet_index=int(gold),
            import_statement=r.get("import_statement", ""),
            code=r.get("code", ""),
            next_line=r.get("next_line", ""),
        ))
    if limit is not None:
        samples = samples[:limit]
    return samples
