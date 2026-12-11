"""normalize_code()/normalize_name() accept either a PIN or a spoken
passphrase, matched case- and whitespace-insensitively; match() finds the
device a spoken target means - the same rule peers uses."""
import ovos_skill_intercom.common as mod


def test_normalize_code_lowercases():
    assert mod.normalize_code("Four Seven Two Nine") == "four seven two nine"


def test_normalize_code_collapses_whitespace():
    assert mod.normalize_code("  four   seven  two nine  ") == "four seven two nine"


def test_normalize_code_accepts_digits():
    assert mod.normalize_code("4729") == "4729"


def test_normalize_code_empty_returns_none():
    assert mod.normalize_code("") is None
    assert mod.normalize_code(None) is None
    assert mod.normalize_code("   ") is None


def test_normalize_name_same_as_code():
    assert mod.normalize_name("Living Room") == mod.normalize_code("Living Room")


def test_two_differently_spoken_but_equal_codes_match():
    a = mod.normalize_code("Four Seven Two Nine")
    b = mod.normalize_code("four  seven two   nine")
    assert a == b


def test_match_exact_first():
    assert mod.match("Bedroom", ["bedroom", "guest bedroom"]) == ["bedroom"]


def test_match_name_inside_the_target():
    """"send a message to THE bedroom" gives target "the bedroom";
    "soveværelset" holds a device called "Soveværelse"."""
    assert mod.match("the bedroom", ["bedroom", "kitchen"]) == ["bedroom"]
    assert mod.match("soveværelset", ["Soveværelse"]) == ["soveværelse"]


def test_match_longest_wins_and_never_the_reverse():
    assert mod.match("the guest bedroom", ["bedroom", "guest bedroom"]) == ["guest bedroom"]
    assert mod.match("bed", ["bedroom"]) == []
    assert mod.match("a big hall", ["a"]) == []          # too short to be found inside
