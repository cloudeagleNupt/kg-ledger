"""ICG — Industry Chain Graph（产业链图谱投研系统）.

独立于 AML 系统的业务域包；复用 KG-Ledger 的基座（foundry-ontology-open）、
LLM 客户端（aml.llm）与哈希链审计（aml.audit_chain）。
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]  # KG-Ledger 项目根
for _p in (_ROOT / "src", _ROOT / "third_party" / "foundry-ontology-open"):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
