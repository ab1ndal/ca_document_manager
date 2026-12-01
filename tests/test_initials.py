"""Member initials: default derivation, conflict extension, manual validation (pure)."""
from __future__ import annotations

import pytest

from backend.initials import check_initials, default_initials, unique_initials


@pytest.mark.parametrize("name, expected", [
    ("Eleanor Siow", "ES"),
    ("Yue Hua", "YH"),
    ("Mohamad El Hamoui", "MEH"),
    ("Jessica  Wheeler", "JW"),
    ("Alex Zha", "AZ"),
    ("  alex   zha  ", "AZ"),
    ("Madonna", "M"),
    ("Mary Ann De Souza", "MAS"),  # 4+ parts: first two and the last
    ("José Ñúñez", "JN"),  # accents fold to the base letter
    ("O'Brien Pat-Smith", "OP"),  # punctuation dropped inside a part
    ("Alex 3rd Zha", "ARZ"),  # digits dropped; "3rd" still has letters
    ("Alex 123 Zha", "AZ"),  # a part with no letters is ignored
    ("李 Wei", "W"),  # no A-Z base letter: dropped
    ("", ""),
    (None, ""),
    ("  - 42 ", ""),
])
def test_default_initials(name, expected):
    assert default_initials(name) == expected


def test_unique_initials_free_default():
    assert unique_initials("Eleanor Siow", []) == "ES"
    assert unique_initials("Eleanor Siow", ["YH", None, ""]) == "ES"


def test_unique_initials_extends_with_last_name_letters():
    assert unique_initials("Eleanor Siow", ["ES"]) == "ESI"
    assert unique_initials("Eleanor Siow", ["es", "esi"]) == "ESIO"  # any case


def test_unique_initials_falls_back_to_a_number():
    # ESIOW would be 5 letters: past the limit, so a number
    assert unique_initials("Eleanor Siow", ["ES", "ESI", "ESIO"]) == "ES2"
    assert unique_initials("Eleanor Siow", ["ES", "ESI", "ESIO", "ES2", "ES3"]) == "ES4"
    assert unique_initials("Alex Z", ["AZ"]) == "AZ2"  # nothing to extend with
    assert unique_initials("Madonna", ["M", "MA"]) == "MAD"


def test_unique_initials_three_letter_default_extends_once():
    assert unique_initials("Mohamad El Hamoui", ["MEH"]) == "MEHA"
    assert unique_initials("Mohamad El Hamoui", ["MEH", "MEHA"]) == "MEH2"


def test_numbered_initials_never_exceed_four_characters():
    taken = ["MEH", "MEHA"] + [f"MEH{n}" for n in range(2, 10)]
    assert unique_initials("Mohamad El Hamoui", taken) == "ME10"
    taken += [f"ME{n}" for n in range(10, 100)]
    assert unique_initials("Mohamad El Hamoui", taken) == "M100"
    taken += [f"M{n}" for n in range(100, 1000)]
    assert unique_initials("Mohamad El Hamoui", taken) == ""  # left to a person
    assert all(len(unique_initials("Mohamad El Hamoui", taken[:k])) <= 4
               for k in range(0, len(taken), 37))


def test_unique_initials_no_letters():
    assert unique_initials("", ["ES"]) == ""
    assert unique_initials("42", []) == ""


@pytest.mark.parametrize("value, expected", [("es", "ES"), (" Esi ", "ESI"), ("A", "A"),
                                             ("ABCD", "ABCD")])
def test_check_initials_ok(value, expected):
    assert check_initials(value) == expected


@pytest.mark.parametrize("bad", ["", "  ", None, "ABCDE", "E2", "E.S", "É", "E S"])
def test_check_initials_rejects(bad):
    with pytest.raises(ValueError):
        check_initials(bad)
