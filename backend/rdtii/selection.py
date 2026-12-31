"""Which indicators a run covers. The unit is the indicator; a pillar is short for all of its own.

`only` below is None for a run over whole pillars, else the indicator ids it is limited to. A
choice that names every indicator of its pillars IS the pillar run: same name, same cache key.
"""
from __future__ import annotations

import hashlib
import re
from typing import Iterable, Sequence

from ..schemas import Indicator
from .codes import to_rdtii_code
from .indicators import get_indicators

#: P4-I3 · p4i3 · P4-I01 (= 4.01) · P12-I4.1 (= 12.4.1)
_INTERNAL = re.compile(r"^P?(\d{1,2})[-_ ]?I(\d{1,2}(?:\.\d{1,2})?)$", re.I)
_MAX_NAMED = 8                                  # more than this and the file name carries a hash


def resolve(text: str) -> Indicator:
    """The indicator meant by `6.4`, `P6-I4`, `4.01` or `P4-I3`. ValueError when there is none.
    `4.01` and `4.1` are two indicators, so a leading zero is tried as written first."""
    raw = str(text or "").strip()
    m = _INTERNAL.match(raw)
    codes = [raw]
    if m:
        codes = [f"{int(m[1])}.{m[2]}"]
        if "." not in m[2]:
            codes.append(f"{int(m[1])}.{int(m[2])}")
    for code in codes:
        for i in (get_indicators(int(code.split(".")[0])) if code.split(".")[0].isdecimal() else ()):
            if to_rdtii_code(i.indicator_id) == code:
                return i
    raise ValueError(f"{raw!r} is not an RDTII indicator this tool covers (use 6.4 or P6-I4)")


def choose(pillars: Iterable[int] | None, indicators: Iterable[str] | None
           ) -> tuple[list[int], list[str] | None]:
    """(pillars the run touches, `only`). Whole `pillars` plus the single `indicators`."""
    whole = list(dict.fromkeys(int(p) for p in pillars or ()))
    picked = [resolve(t) for t in indicators or ()]
    touched = list(dict.fromkeys(whole + [i.pillar for i in picked]))
    if picked:
        touched.sort()
    want = {i.indicator_id for i in picked}
    ids = [i.indicator_id for p in touched for i in get_indicators(p)
           if p in whole or i.indicator_id in want]
    full = [i.indicator_id for p in touched for i in get_indicators(p)]
    return touched, None if ids == full else ids


def indicators_of(pillars: Sequence[int], only: Sequence[str] | None = None) -> list[Indicator]:
    """The run's indicators, in the framework's order."""
    return [i for p in pillars for i in get_indicators(p)
            if only is None or i.indicator_id in only]


def tag(pillars: Sequence[int], only: Sequence[str] | None = None) -> str:
    """The run's part of a file name: `P67`, or `I4-3+10-1` for single indicators. The second
    never matches the `<EC>_P67_*` the scoring tools look for, and has no dot or underscore."""
    if only is None:
        return "P" + "".join(map(str, pillars))
    codes = [to_rdtii_code(i).replace(".", "-") for i in only]
    if len(codes) > _MAX_NAMED:
        return f"I{len(codes)}of" + hashlib.sha1("|".join(codes).encode()).hexdigest()[:8]
    return "I" + "+".join(codes)


def label(pillars: Sequence[int], only: Sequence[str] | None = None) -> str:
    """The same for a reader: `topic 6, 7` or `indicator 4.3, 10.1`."""
    if not only:
        return "topic " + ", ".join(map(str, pillars))
    return "indicator " + ", ".join(to_rdtii_code(i) for i in only)


def covers(meta_indicators: Sequence[str] | None, indicator_id: str) -> bool:
    """Whether a stored run assessed this indicator (an empty list means: all of its pillars)."""
    return not meta_indicators or indicator_id in meta_indicators

