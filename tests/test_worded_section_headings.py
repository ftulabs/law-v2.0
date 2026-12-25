"""A reprint that heads its sections "Section 129. Title" is cut at every section."""
from backend.pipeline.extraction import _boundaries, _worded_sections
from backend.schemas import Economy


def _act(n):
    return "\n".join(f"Section {i}. Duty number {i}\n(1) A data user shall keep record {i} as required\n"
                     f"by section {i} of this Act." for i in range(1, n + 1))


def test_every_worded_section_is_a_unit():
    assert [b[2] for b in _boundaries(_act(30), Economy.MY)] == [f"Section {i}" for i in range(1, 31)]


def test_cross_references_in_a_numbered_act_cut_nothing():
    body = "\n".join(f"{i}. (1) A person who acts under\nSection {i}. The Minister may act {i}."
                     for i in range(1, 31))
    assert not any(b[2].startswith("Section") for b in _boundaries(body, Economy.MY))


def test_the_same_reference_repeated_is_not_a_run():
    assert _worded_sections("Section 7. The Act\n" * 12, 0) == []
