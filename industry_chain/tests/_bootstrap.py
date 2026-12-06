"""测试引导：让 icg 与项目 src 可导入。"""

import sys
from pathlib import Path

ICG_ROOT = Path(__file__).resolve().parents[1]
if str(ICG_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ICG_ROOT / "src"))
