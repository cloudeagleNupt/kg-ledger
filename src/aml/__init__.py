"""AML demo package built on the foundry-ontology-open base.

Importing this package makes the vendored Palantir-style ontology library
(third_party/foundry-ontology-open) importable as ``foundry_ontology``.
"""

import sys
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2] / "third_party" / "foundry-ontology-open"
if _BASE.is_dir() and str(_BASE) not in sys.path:
    sys.path.insert(0, str(_BASE))
