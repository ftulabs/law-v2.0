"""`tools/collect_laws.py`: laws and their articles in files, without a language model."""
import csv
import json

from backend.pipeline import discovery, volumes
from backend.schemas import DiscoveredDoc
from tools import collect_laws

LAW = "<html><body>" + "".join(
    f"<p>Pasal {n}</p><p>Penyelenggara wajib menyimpan data pribadi selama lima tahun ({n}).</p>"
    for n in range(1, 6)) + "</body></html>"


def _read(tmp_path, eco="ID"):
    laws = list(csv.DictReader(open(tmp_path / f"{eco}_laws.csv", encoding="utf-8-sig")))
    provs = [json.loads(x) for x in open(tmp_path / f"{eco}_provisions.jsonl", encoding="utf-8")]
    return laws, provs


def test_own_file_is_split_into_its_articles(tmp_path):
    f = tmp_path / "uu.html"
    f.write_text(LAW, encoding="utf-8")
    assert collect_laws.main(["--economy", "ID", "--files", str(f), "--out", str(tmp_path)]) == 0
    laws, provs = _read(tmp_path)
    assert laws[0]["split_state"] == "units" and int(laws[0]["units"]) == len(provs) == 5
    assert provs[2]["article"] == "Pasal 3" and "lima tahun (3)" in provs[2]["text"]


def test_a_law_that_fails_is_recorded_and_the_rest_go_on(tmp_path, monkeypatch):
    def doc(i):
        return DiscoveredDoc(doc_id=i, economy="ID", title=i, source_url=f"https://x.test/{i}",
                             portal="p", fmt="html")
    monkeypatch.setattr(discovery, "discover_live",
                        lambda e, p, log=print: [doc("a"), doc("b")] if p == 6 else [doc("b")])

    def fetch(d, log=print):
        if d.doc_id == "a":
            raise OSError("cut off")
        return volumes.Body()
    monkeypatch.setattr(volumes, "fetch_body", fetch)
    assert collect_laws.main(["--economy", "ID", "--out", str(tmp_path)]) == 0
    laws, provs = _read(tmp_path)
    assert [(x["doc_id"], x["pillars"], x["split_state"]) for x in laws] == [
        ("a", "6", "failed: OSError"), ("b", "6 7", "not received")]
    assert provs == []
