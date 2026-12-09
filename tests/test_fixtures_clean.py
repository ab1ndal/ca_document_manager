"""The submittal fixtures hold no real ids, emails, URLs or storage urns (plan Task 0 Step 1):
the documented examples today, the anonymized probe payloads once Task 0 has run."""
from pathlib import Path

import pytest

from backend.submittals_probe import fixture_leaks

FIX = Path(__file__).parent / "fixtures" / "submittals"
FILES = sorted(p for p in FIX.iterdir() if p.is_file())


# names the first probe run let through in titles (trade partners, vendors, the project):
# never again in a fixture, whatever the scanner above allows
DENY = ("malcolm", "wcg", "dayton", "bar lock", "ansul", "nelson stud", "hrc-670",
        "idea machine", "ucsf")


def test_fixture_dir_present():
    assert any(p.suffix == ".json" for p in FILES)


def fixture_text(path: Path) -> str:
    """A fixture's text: a workbook's every cell (all sheets), else the file as UTF-8."""
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            return "\n".join(str(c) for ws in wb.worksheets
                             for row in ws.iter_rows(values_only=True)
                             for c in row if c is not None)
        finally:
            wb.close()
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_fixture_is_clean(path):
    assert fixture_leaks(fixture_text(path)) == []


@pytest.mark.parametrize("text, reason", [
    ("someone@example.com", "'@'"),
    ("urn:adsk.objects:os.object:bucket/key", "'urn:'"),
    ("see https://developer.api.autodesk.com/x", "a URL"),
    ("?X-Amz-Signature=abc", "an x-amz string"),
    ("3f2a9c1e-1b2c-4d5e-8f90-1234567890ab", "a real UUID"),
])
def test_scanner_catches(text, reason):
    assert reason in fixture_leaks(text)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_fixture_holds_no_known_real_names(path):
    text = fixture_text(path).casefold()
    assert [n for n in DENY if n in text] == []


def test_scanner_allows_stable_fakes():
    assert fixture_leaks('{"id": "00000000-0000-0000-0000-000000000007", "u": "user-0001"}') == []
