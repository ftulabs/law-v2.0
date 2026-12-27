"""Scanned English whose words came out run together (`backend/providers/word_spaces.py`)."""
import numpy as np

from backend.providers import word_spaces as ws

JAMMED = ["41.17TheLlCENSEEshallmaintainallcommercialrecords", "communicationsexchangedonthenetwork",
          "atleastoneyearforscrutinybytheLicensor", "41"]
READ = ["41.17 The LICENSEE shall maintain all commercial records",
        "communications exchanged on the network", "something else entirely was read here"]
IMG = np.full((200, 900, 3), 255, dtype=np.uint8)
BOXES = [[[0, y], [800, y], [800, y + 30], [0, y + 30]] for y in (0, 40, 80, 120)]


def test_a_jammed_page_gets_its_spaces_and_keeps_a_line_the_second_reading_disputes():
    out = ws.restore(IMG, BOXES, JAMMED, read=lambda crops: READ[:len(crops)])
    assert out == [READ[0], READ[1], JAMMED[2], "41"]


def test_an_ordinary_page_is_not_read_again():
    def never(_):
        raise AssertionError("read again")
    lines = ["untuk mempertanggungjawabkan perbuatan", "The licensee shall maintain records"]
    assert ws.restore(IMG, BOXES, lines, read=never) == lines


def test_a_reading_that_loses_accents_is_refused():
    assert not ws.same_letters("Aprovaocódigopenaleaslegislaçõesavulsas", "Aprova o codigo penal e as legislacoes avulsas")


def test_a_long_document_with_two_such_runs_is_not_read_again():
    text = "communicationsexchangedonthenetwork atleastoneyearforscrutinybythe"
    assert ws.is_jammed(text) and not ws.is_jammed(text, pages=80)


def test_without_the_model_the_first_reading_stands():
    assert ws.restore(IMG, BOXES, JAMMED, read=lambda _: None) == JAMMED
