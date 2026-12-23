"""Every document says what kind it is. All titles here are invented."""
from __future__ import annotations

import pytest

from backend.rdtii import document_family as F
from backend.schemas import DiscoveredDoc, DocFormat, Economy


@pytest.mark.parametrize("economy,title,family", [
    ("SG", "Harbour Lighting Act 1999", F.ACT),
    ("IN", "Harbour Authority (Maintenance of Records) Rules, 2005", F.SUBSIDIARY),
    ("IN", "Harbour Authority (Maintenance of Records) Regulations, 2015 (amended upto 2020)",
     F.SUBSIDIARY),
    ("IN", "Master Direction on Harbour Technology Governance", F.DIRECTION),
    ("IN", "Unified Licence (UL) agreement for harbour services", F.LICENCE),
    ("SG", "Advisory Guidelines on Harbour Records", F.GUIDELINE),
    ("MY", "Code of Practice for the Harbour Sector", F.CODE),
    ("AU", "Harbour Security Strategy", F.POLICY),
    ("TH", "ประกาศคณะกรรมการท่าเรือ เรื่อง แนวทางการเก็บรักษาข้อมูล", F.SUBSIDIARY),
    ("TH", "พระราชบัญญัติท่าเรือ พ.ศ. 2550", F.ACT),
    ("TH", "แนวปฏิบัติสำหรับผู้ควบคุมท่าเรือ", F.GUIDELINE),
    ("ID", "Peraturan Menteri Perhubungan Nomor 5 Tahun 2020", F.SUBSIDIARY),
    ("ID", "Undang-undang (UU) Nomor 5 Tahun 1999", F.ACT),
    ("ID", "Surat Edaran Otoritas Pelabuhan Nomor 1", F.CIRCULAR),
    ("CN", "港口数据管理办法（试行）", F.SUBSIDIARY),
    ("CN", "信息安全技术 港口信息安全规范", F.CODE),
    ("CN", "中华人民共和国港口法", F.ACT),
    ("SG", "Harbour lights", None),
])
def test_family_is_read_from_the_title(economy, title, family):
    assert F.classify(title, economy) == family


def _doc(**kw):
    return DiscoveredDoc(**{**dict(doc_id="x", economy=Economy.IN, title="Harbour Rules, 2005",
                                   source_url="u", portal="p", fmt=DocFormat.HTML), **kw})


def test_every_document_carries_a_family_and_the_lanes_word_outranks_the_title():
    assert _doc().document_family == F.SUBSIDIARY
    assert _doc(document_family=F.LICENCE).document_family == F.LICENCE
    assert _doc(title="Harbour lights").document_family is None
