"""Which indicators of pillars 6 and 7 a shared search phrase is for.

Some native word lists are kept per pillar or per language (law titles in seven languages,
Mongolia's and Thailand's search terms). That is right for a whole pillar; a pass over ONE
indicator would then search and rank with its neighbours' words. `own` keeps the phrases for the
indicators of the pass. A list used for a whole pillar comes back unchanged.

Assigned 2026-12-30 from each phrase's meaning and the notes beside it in the lists. NOT MEASURED.
A phrase missing here is kept for every indicator.
"""
from __future__ import annotations

from typing import Iterable, Sequence

_DATA = ("P6-I1", "P6-I2", "P6-I3", "P6-I4", "P7-I1", "P7-I4")       # personal-data laws
_CYBER = ("P6-I3", "P7-I2")
_TELECOM = ("P6-I2", "P6-I3", "P7-I1", "P7-I2", "P7-I3", "P7-I5")
_ETRADE = ("P6-I2", "P6-I3", "P7-I1", "P7-I3")
_RECORDS = ("P6-I2", "P7-I3")
_CREDIT = ("P6-I1", "P6-I2", "P7-I1", "P7-I3")
_ACCESS = ("P7-I5",)
_SECRETS = ("P6-I1", "P7-I5")

_PHRASES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (_DATA, ("个人信息保护", "数据安全", "ข้อมูลส่วนบุคคล", "ຂໍ້ມູນ", "pelindungan data pribadi",
             "perlindungan data pribadi", "protecao de dados", "proteccao de dados",
             "dados pessoais", "персональных данных", "персональные данные",
             "хүний хувийн мэдээлэл", "мэдээлэл хамгаалах")),
    (("P6-I1", "P6-I4"), ("数据出境", "ข้อมูลส่วนบุคคลไปยังต่างประเทศ")),
    (("P6-I1", "P6-I2"), ("ไว้ในประเทศไทย",)),
    (("P7-I4",), ("เจ้าหน้าที่คุ้มครองข้อมูลส่วนบุคคล",)),
    (("P7-I3", "P7-I5"), ("ข้อมูลจราจรทางคอมพิวเตอร์",)),
    (("P6-I3", "P7-I4"), ("эмзэг мэдээлэл",)),
    (("P6-I3", "P7-I5"), ("нийтийн мэдээлэл",)),
    (_CYBER, ("网络安全", "关键信息基础设施", "ความมั่นคงปลอดภัยไซเบอร์", "ໄຊເບີ", "keamanan siber",
              "keamanan dan ketahanan siber", "cibersegur", "информационной безопасности",
              "кибер аюулгүй", "мэдээллийн аюулгүй", "密码法", "商用密码")),
    (_TELECOM, ("电信条例", "电信业务", "โทรคมนาคม", "ໂທລະຄົມ", "ການສື່ສານ", "telekomunikasi",
                "telecomunicacoes", "связи", '"харилцаа холбоо" тухай')),
    (_ETRADE, ("电子商务", "电子签名", "ธุรกรรมทางอิเล็กทรอนิกส์", "ອີເລັກໂຕຣນິກ", "ເອເລັກໂຕຣນິກ",
               "informasi dan transaksi elektronik",
               "penyelenggaraan sistem dan transaksi elektronik", "comercio electronico",
               "transaccoes electronicas", "электронной подписи", "цахим гарын",
               "информации, информационных технологиях")),
    (_CREDIT, ("征信业", "ข้อมูลเครดิต")),
    (("P6-I1", "P6-I2"), ("ระบบการชำระเงิน", "บัตรเดบิต")),
    (_RECORDS, ("档案法", "会计法", "การบัญชี", "ບັນຊີ", "ລັດວິສາຫະກິດ", "dokumen perusahaan",
                "arquivo", "sociedades comerciais", "бухгалтерском учете", "архивын")),
    (("P7-I3", "P7-I5"), ("ฟอกเงิน", "ประมวลรัษฎากร")),
    (("P7-I1",), ("สุขภาพ", "rahasia dagang", "коммерческой тайне")),
    (("P6-I2", "P7-I2", "P7-I3", "P7-I5"), ("คอมพิวเตอร์",)),
    (("P7-I2", "P7-I5"), ("反电信网络诈骗",)),
    (_SECRETS, ("保守国家秘密", "国家安全法", "государственной тайне", "төрийн нууц",
                "seguranca nacional")),
    (_ACCESS, ("刑法", "刑事诉讼", "อาญา", "ອາຍາ", "hukum acara pidana",
               "kitab undang-undang hukum pidana", "criminal", "processo penal", "codigo penal",
               "уголовно-процессуальный", "уголовный кодекс", "ข่าวกรอง", "วิธีพิจารณาความอาญา",
               "สอบสวนคดีพิเศษ", "ข้อมูลข่าวสารของราชการ", "ข่าวสารของราชการ", "ສະຖິຕິ",
               "keterbukaan informasi publik", "банкны тухай")),
)
_FOR: dict[str, set[str]] = {}
for _inds, _texts in _PHRASES:
    for _t in _texts:
        _FOR.setdefault(_t, set()).update(_inds)


def part_of_pillar(indicators: Iterable | None) -> bool:
    """True when these leave out some indicator of a pillar they belong to."""
    from .indicators import get_indicators                          # noqa: PLC0415
    have: dict[int, int] = {}
    for i in indicators or ():
        have[i.pillar] = have.get(i.pillar, 0) + 1
    return any(n < len(get_indicators(p)) for p, n in have.items())


def own(terms: Sequence[str], indicators, *, or_all: bool = True) -> list[str]:
    """Those of `terms` that are for these indicators; all of them (`or_all`) when that is none."""
    terms = list(terms)
    inds = list(indicators or ())
    if not part_of_pillar(inds):
        return terms
    want = {i.indicator_id for i in inds}
    kept = [t for t in terms if t not in _FOR or _FOR[t] & want]
    return kept or (terms if or_all else [])
