"""The frontend's status label map matches the backend's status names (drift guard)."""
import re
from pathlib import Path

from backend.acc.fields import STATUS_OPTIONS

LABELS_JS = Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "labels.js"


def test_labels_js_matches_status_options():
    text = LABELS_JS.read_text(encoding="utf-8")
    block = re.search(r"const STATUS = \{(.*?)\};", text, re.S)
    assert block, "const STATUS = {...} not found in labels.js"
    labels = dict(re.findall(r'(\w+): "([^"]+)"', block.group(1)))
    assert labels == {i.lower(): n for i, n in STATUS_OPTIONS}
