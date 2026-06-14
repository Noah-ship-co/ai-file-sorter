from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOC_MANAGER = ROOT / "doc_manager"

if str(DOC_MANAGER) not in sys.path:
    sys.path.insert(0, str(DOC_MANAGER))
