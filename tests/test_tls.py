"""`backend/pipeline/tls.py`: a missing issuer certificate is supplied, checking stays on."""
from __future__ import annotations

import ssl

from backend.pipeline import tls


def test_checking_stays_on():
    ctx = tls.context()
    assert ctx.verify_mode is ssl.CERT_REQUIRED and ctx.check_hostname
    assert not ctx.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN   # an intermediate is no anchor


def test_the_supplied_certificates_are_intermediates_only():
    alone = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    alone.load_verify_locations(tls.OMITTED)
    held = alone.get_ca_certs()
    assert held
    for cert in held:
        assert cert["issuer"] != cert["subject"]                  # self-signed would be a root
