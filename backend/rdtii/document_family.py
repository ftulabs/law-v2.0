"""What KIND of document is this: an Act, a regulation, a guideline, a code, a licence …?

Discovery reaches well past Acts, and each kind numbers its citable units its own way: an Act has
sections, a Thai notification has ข้อ, a guideline has paragraphs 4.1, 4.2, a licence has
conditions. The family is therefore DATA on every document (`DiscoveredDoc.document_family`):
`extraction` chooses the splitter's fallbacks and the citation label by it, and a reviewer can be
told that a row rests on a guideline and not on a statute.

Read from the instrument's own NAME, like `instrument.classify`, which answers a different
question (may this be scored at all). A listing that files its rows by kind says so in
data/sources.yaml (`family:`), and that outranks the name. Nothing here names an instrument:
these are the type words each legal system puts in a title.
"""
from __future__ import annotations

import re

ACT = "act"                      # statute, code, law passed by the legislature
SUBSIDIARY = "subsidiary"        # regulations, rules, decrees, ministerial orders and notifications
DIRECTION = "direction"          # a regulator's binding directions / master directions / handbook
GUIDELINE = "guideline"          # guidance, advisory guidelines, practice notes
CODE = "code"                    # code of practice, technical or security standard
LICENCE = "licence"              # licence, licence agreement and its conditions
CIRCULAR = "circular"            # circular, circular letter, administrative notice
POLICY = "policy"                # strategy, policy, plan
FAMILIES = (ACT, SUBSIDIARY, DIRECTION, GUIDELINE, CODE, LICENCE, CIRCULAR, POLICY)

LABEL = {ACT: "Act", SUBSIDIARY: "Regulation, rule or order", DIRECTION: "Regulator's direction",
         GUIDELINE: "Guideline", CODE: "Code or standard", LICENCE: "Licence",
         CIRCULAR: "Circular or notice", POLICY: "Policy or strategy"}

# Per country, first match wins. A country's own list is tried before the English one.
_BY_ECONOMY: dict[str, list[tuple[str, str]]] = {
    "TH": [
        # The type word leads a Thai title, so it is anchored: a notification that lays down
        # guidelines is a notification, and one made under an Act names that Act further on.
        (ACT, r"^(?:พระราชบัญญัติ|พระราชกำหนด|ประมวลกฎหมาย|รัฐธรรมนูญ)"),
        (SUBSIDIARY, r"^(?:พระราชกฤษฎีกา|กฎกระทรวง|ประกาศ|ระเบียบ|ข้อบังคับ|ข้อกำหนด|คำสั่ง)"),
        (CIRCULAR, r"^(?:หนังสือเวียน|ที่\s*(?:ธปท|ฝ))"),
        (GUIDELINE, r"^(?:แนวปฏิบัติ|แนวทาง|คู่มือ)"),
        (CODE, r"^(?:มาตรฐาน|ประมวลแนวทาง)"),
        (POLICY, r"^(?:นโยบาย|ยุทธศาสตร์|แผน)"),
    ],
    "ID": [
        (ACT, r"^(?:undang-undang|uu\b|peraturan pemerintah pengganti|perpu\b)"),
        (CIRCULAR, r"^surat edaran"),
        (SUBSIDIARY, r"^(?:peraturan|keputusan|instruksi|qanun)"),
    ],
    "CN": [
        (CODE, r"\bGB\s?/?\s?[TZ]?\s*\d|\bJR/T\b|\bYD/T\b|技术规范$|标准$|标准（|规范》?$"),
        (GUIDELINE, r"(?:指南|指引)(?:[（(].*)?$"),
        (POLICY, r"(?:规划|纲要|战略|方案|计划)(?:[（(].*)?$"),
        (SUBSIDIARY, r"(?:条例|办法|规定|细则|规则|决定|命令|令)(?:[（(].*)?$"),
        (CIRCULAR, r"(?:通知|通告|公告|意见|函)(?:[（(].*)?$"),
        (ACT, r"法(?:[（(].*)?$"),
    ],
    "MN": [
        (ACT, r"(?:хууль|\bтухай)\s*(?:/.*)?$"),
        (SUBSIDIARY, r"журам|дүрэм|тогтоол|тушаал|заавар|шаардлага"),
        (POLICY, r"бодлого|стратеги|хөтөлбөр"),
    ],
    "RU": [
        (ACT, r"федеральн\w+ закон|\bкодекс|конституци"),
        (SUBSIDIARY, r"постановлени|приказ|\bуказ\b|распоряжени|правила|положени|указани"),
        (POLICY, r"стратеги|доктрин|концепци"),
    ],
    "TL": [
        (ACT, r"^\s*(?:lei|código|constituiç)"),
        (SUBSIDIARY, r"decreto|resoluç|diploma ministerial|despacho|regulamento"),
    ],
    "MY": [
        (CODE, r"\btata amalan\b|\bkod amalan\b|\bpiawaian\b"),
        (GUIDELINE, r"\bgaris panduan\b"),
        (SUBSIDIARY, r"\bperaturan-peraturan\b|\bperintah\b|\bkaedah"),
        (ACT, r"\bakta\b"),
        (CIRCULAR, r"\bpekeliling\b"),
    ],
}

# The type word that ENDS an English name decides ("… (Maintenance of Records) Rules, 2005"),
# before the words inside it: "Guidelines for Cyber Café Rules" are Rules.
_TAIL = r"(?:\s*,?\s*(?:no\.?\s*\S+\s*(?:of)?\s*)?(?:\d{4})?)?\s*(?:[(\[–—-].*)?$"
_ENGLISH = [
    (ACT, r"\b(?:act|ordinance)" + _TAIL),
    (SUBSIDIARY, r"\b(?:regulations?|rules?|orders?|by-?laws?|determination)" + _TAIL),
    (LICENCE, r"\blicen[cs]es?\b.*\b(?:agreement|conditions?|terms)\b|"
              r"\b(?:unified|class|facilities|service) licen[cs]e\b|\blicen[cs]e" + _TAIL),
    (CODE, r"\bcodes? of (?:practice|conduct)\b|\b(?:technical|security|data) standards?\b|"
           r"\bstandards?" + _TAIL + r"|\bspecifications?\b"),
    (GUIDELINE, r"\bguidelines?\b|\bguidance\b|\bguides?\b|\bpractice notes?\b|\bframework\b"),
    (DIRECTION, r"\b(?:master |interim )?directions?\b|\bdirectives?\b|\bhandbook\b"),
    (CIRCULAR, r"\bcirculars?\b|\bnotices?\b|\bletter\b"),
    (SUBSIDIARY, r"\bregulations?\b|\brules\b|\bnotifications?\b|\bdecree\b|\border\b"),
    (POLICY, r"\bstrateg(?:y|ies)\b|\bpolicy\b|\bplan\b"),
    (ACT, r"\bact\b|\bcode\b|\blaw\b"),
]


def _compile(rules):
    return [(fam, re.compile(rx, re.I)) for fam, rx in rules]


_NATIVE_RX = {ec: _compile(rules) for ec, rules in _BY_ECONOMY.items()}
_ENGLISH_RX = _compile(_ENGLISH)


def classify(title: str, economy: str | None = None) -> str | None:
    """The family a title states, or None when it states none (that is an answer too: nothing
    downstream may treat an unknown document as an Act)."""
    name = " ".join((title or "").split())
    if not name:
        return None
    for fam, rx in _NATIVE_RX.get((economy or "").upper(), []):
        if rx.search(name):
            return fam
    for fam, rx in _ENGLISH_RX:
        if rx.search(name):
            return fam
    return None
