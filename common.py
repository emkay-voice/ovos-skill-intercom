"""What both ways of sending share: how names and codes are compared, how a
spoken target finds a device, and the bus event a received message becomes."""

#: a received message, handed to the skill's own bus thread to be said
INCOMING_MESSAGE_BUS_EVENT = "ovos.intercom.message.received"


def normalize_code(raw):
    """The shared code is just a STRING comparison, not a parsed
    number - "4 7 2 9" and "fire syv to ni" are both valid as long as
    the same words are spoken consistently every time (both when
    configuring a device and when sending from another one). Avoids
    needing any number-parsing at all: lowercase, collapse internal
    whitespace to single spaces, strip. Returns None for empty/blank
    input rather than an empty string, so callers can use a plain
    truthy check for "is a code actually set"."""
    if not raw:
        return None
    normalized = " ".join(str(raw).strip().lower().split())
    return normalized or None


def normalize_name(raw):
    """Same normalization as normalize_code() - device names are
    matched case-insensitively and whitespace-insensitively too
    ("Soveværelset" and "soveværelset" must be the same target)."""
    return normalize_code(raw)


def match(target, names):
    """The names among ``names`` that a spoken target means: an exact
    match first, else the names CONTAINED in the target, the longest
    winning - Padatious captures "send a message to THE bedroom" as
    "the bedroom", and "soveværelset" holds a device called
    "Soveværelse". One-directional on purpose: a device called "a"
    must not match every target with the letter a in it, hence also
    the 3-letter minimum. The same rule peers uses (SPEC.md 2.4)."""
    target = normalize_name(target)
    if not target:
        return []
    names = [n for n in (normalize_name(n) for n in names) if n]
    exact = [n for n in names if n == target]
    if exact:
        return exact
    inside = [n for n in names if len(n) >= 3 and n in target]
    longest = max((len(n) for n in inside), default=0)
    return [n for n in inside if len(n) == longest]
