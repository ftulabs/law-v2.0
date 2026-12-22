"""What a government web site prints around a law on every page: menu, print button, footer.

Not the law, so it must not reach a provision or a quote. Only frames with fixed wording at both
ends are listed; a page without them is returned as it came.
"""
from __future__ import annotations

import re

# cac.gov.cn, all 96 stored pages: tab title, menu, title, date, source, 【打印】【纠错】, THE TEXT,
# 关闭 (close), share buttons, "Produced By CMS … publishdate:2024/01/05 22:52:13".
_CAC_HEAD = re.compile(r"\A[^\n]*\n\s*设为首页\n.*?【纠错】[^\S\n]*(?:\n|\Z)", re.S)
_CAC_TAIL = re.compile(r"\n?[^\S\n]*关闭\s*\n(?=\s*(?:学习强国|中央网络安全和信息化委员会办公室)\s*\n)"
                       r"(?:(?!【纠错】).)*\Z", re.S)


def strip(text: str) -> str:
    """`text` without the site's frame. The words between are untouched."""
    head = _CAC_HEAD.match(text)
    if not head:
        return text
    body = text[head.end():]
    return _CAC_TAIL.sub("", body)
