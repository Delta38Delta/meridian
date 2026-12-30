"""Reading angles as people type them: decimal degrees or DDD-MM-SS."""

from __future__ import annotations

_DMS_JUNK = {ord(c): " " for c in "°'\"dmsDMS:"}

# A real hyphen-minus "-" is what parse_angle_value's DMS separator and
# leading-negative-sign logic look for, but it's easy to end up with a
# lookalike dash instead -- a word processor or PDF's "smart" typography,
# or macOS's own text substitution inside a WKWebView-based text field
# (which the packaged desktop app uses) can silently turn a typed "-" into
# an en dash, em dash, or true minus sign. Normalize all of these to a
# plain hyphen before anything else, so "234–11–34" parses exactly like
# "234-11-34" instead of failing as "not a valid angle".
_DASH_LOOKALIKES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"})


def parse_angle_value(raw: str) -> float:
    """Decimal degrees, accepting either a plain float ("163.991667") or a
    DDD-MM-SS string -- degrees zero-padded to 3 digits per survey convention
    ("163-59-30", "009-15-30", "163°59'30\""). The padding is cosmetic only:
    "9-15-30" parses identically to "009-15-30". En dash/em dash/minus-sign
    lookalikes for "-" are normalized first (see _DASH_LOOKALIKES above)."""
    s = (raw or "").strip()
    if not s:
        raise ValueError("empty angle value")
    s = s.translate(_DASH_LOOKALIKES)
    try:
        return float(s)
    except ValueError:
        pass
    negative = s.startswith("-")
    body = s[1:] if negative else s
    cleaned = body.translate(_DMS_JUNK).replace("-", " ")
    parts = cleaned.split()
    if not (1 <= len(parts) <= 3):
        raise ValueError(f"angle value '{raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise ValueError(f"angle value '{raw}' is not a decimal degree or a DDD-MM-SS string (deg[-min[-sec]])")
    deg, minutes, seconds = (nums + [0.0, 0.0])[:3]
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"angle value '{raw}' has minutes or seconds of 60 or more")
    value = deg + minutes / 60.0 + seconds / 3600.0
    return -value if negative else value
