"""The Zone-1 command (`find_provisions`, used by backend/cli.py) on the bundled sample corpus."""
from backend.config import settings
from backend.pipeline.zone1 import find_provisions
from backend.schemas import Economy


def test_find_provisions_reads_and_ranks_the_sample_corpus(monkeypatch):
    monkeypatch.setattr(settings, "dense_retrieval", False)
    monkeypatch.setattr(settings, "cross_encoder", False)
    res = find_provisions(Economy.SG, 6, use_samples=True, top_k=2, log=lambda _m: None)
    assert res.docs and res.provisions and res.ranked
    assert {r.provision.doc_id for r in res.ranked} <= {d.doc_id for d in res.docs}
