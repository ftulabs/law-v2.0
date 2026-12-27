"""Certificate checking for hosts that send an incomplete certificate chain.

A browser opens such a site because it already holds, or downloads, the issuer certificate the
server forgot to send; Python does neither and reports "unable to get local issuer certificate".
financialservices.gov.in (India, Department of Financial Services) sends the wrong intermediate,
so neither its robots.txt nor any page of it could be read (2026-12-27).

Checking stays ON: `certs/omitted_intermediates.pem` holds only the missing issuer certificates,
each signed by a root certifi already trusts, taken from the address the site's own certificate
names for it. This is not the relaxed list in `fetch.py`, which turns checking off."""
from __future__ import annotations

import ssl
from functools import lru_cache
from pathlib import Path

OMITTED = Path(__file__).with_name("certs") / "omitted_intermediates.pem"


@lru_cache(maxsize=1)
def context() -> ssl.SSLContext:
    """certifi's roots, plus the issuer certificates some servers leave out."""
    import certifi
    ctx = ssl.create_default_context(cafile=certifi.where())
    # An intermediate is not a trust anchor: the chain must still end at one of certifi's roots.
    ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    if OMITTED.exists():
        ctx.load_verify_locations(OMITTED)
    return ctx
