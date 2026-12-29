"""What the quote check asks a provision to show, for the indicators outside pillars 6 and 7.

The check quotes each element from the provision and refuses the row when one cannot be quoted.
Until 2026-12-30 these indicators had no list, so their rows were accepted on the grader's word
alone. Each list names only the subject and the act, not the scoring conditions: a list that asks
for more than that refused sections the panel cites (see P7-I1 in `indicators.py`).

Not here, on purpose: the eleven inverted indicators, where any part of the framework is evidence,
and 5.3, whose evidence is a shareholding figure. DECLARED, NOT MEASURED: no graded run has used
these lists yet.
"""
from __future__ import annotations

_CAP = "the limit or ban it puts on that ownership (a percentage, 'minority', 'reserved for nationals')"

WIDE_ELEMENTS: dict[str, list[str]] = {
    "1.4": ["the goods the duty falls on", "the words imposing an anti-dumping, countervailing or safeguard duty"],
    "2.1": ["the public procurement, tender or government purchase concerned",
            "the words excluding foreign suppliers or goods, or reserving the purchase for local ones"],
    "2.2": ["the public procurement, tender or government contract concerned",
            "the source code, encryption, key, trade secret or IP right the supplier must hand over, or the "
            "encryption or technology it must use"],
    "2.3": ["the public procurement, tender or government purchase concerned",
            "the quota, set-aside, preference, price margin or local-content condition"],
    "3.1": ["the foreign ownership, shares or capital concerned", _CAP],
    "3.2": ["the foreign investor or enterprise concerned",
            "the duty to act through a joint venture, partnership or cooperation with a local party"],
    "3.3": ["the director, manager or officer concerned", "the nationality or residence that person must have"],
    "3.4": ["the investment, acquisition or merger concerned",
            "the review, approval, certificate or power to block it"],
    "3.5": ["the service or supplier concerned",
            "the duty to be incorporated, or have a branch or office, in the country"],
    "4.01": ["the patent application or applicant concerned",
             "the local agent, different treatment or burdensome procedure required"],
    "4.3": ["the patent or patent holder concerned", "the words that limit or condition enforcing the right"],
    "4.9": ["the source code, algorithm, trade secret or confidential technical information concerned",
            "the duty to disclose, deposit, transfer or give access to it"],
    "5.2": ["the foreign ownership of a telecommunications operator or licensee", _CAP],
    "5.5": ["the telecommunications licence, permit or registration concerned",
            "the requirement to hold it or a condition for obtaining it"],
    "8.3": ["the users, subscribers or customers concerned",
            "the duty to identify them, or verify or record who they are"],
    "8.4": ["the intermediary, platform, operator or service provider concerned",
            "the duty to monitor, detect, filter, remove or block content or activity"],
    "9.1": ["the website, content, application or online service concerned",
            "the power or duty to block, filter, restrict or suspend access to it"],
    "9.3": ["the advertising concerned", "the ban, limit, approval, quota or language rule put on it"],
    "9.4": ["the online content, platform, application or digital service concerned",
            "the licence, permit or registration needed to provide it"],
    "10.1": ["the goods or online service concerned", "the words prohibiting its import, supply or use"],
    "10.2": ["the imported goods or online service concerned",
             "the quota, permit, licence, approval or other condition for importing or supplying it"],
    "10.3": ["the goods or services concerned",
             "the share or use of domestic goods, content or services required"],
    "10.4": ["the goods, technology or service concerned",
             "the ban, licence, permit or limit on exporting it"],
    "11.2": ["the equipment or product concerned",
             "how its conformity must be shown (declaration, certificate, approval, testing body)"],
    "11.3": ["the equipment or product concerned",
             "the screening, inspection or testing it must pass"],
    "11.4": ["the encryption, cryptography or cipher concerned",
             "the national algorithm, standard, approval or product that must be used"],
    "12.01": ["the foreign ownership of an e-commerce, online or retail trade business", _CAP],
    "12.2": ["the online purchase, or delivery of goods bought online",
             "the limit put on it (number, value, manner of delivery)"],
    "12.3": ["the e-commerce business, marketplace or commercial website concerned",
             "the licence, permit, certificate or registration it needs"],
    "12.4.1": ["the payment or settlement concerned", "the local bank, account or institution it must go through"],
    "12.4.2": ["the payment, price or transaction concerned", "the currency required, or the currency control on it"],
    "12.4.3": ["the electronic payment, card or payment system concerned",
               "the national security or technical standard it must follow"],
    "12.4.4": ["the payment, e-money or wallet service concerned",
               "the condition for its licence or approval"],
    "12.4.5": ["the payment, balance, top-up or transfer concerned", "the maximum amount"],
    "12.4.6": ["the payment or settlement concerned", "the designated intermediary, switch or clearing house it must use"],
    "12.4.7": ["the electronic payment or credit service concerned", "the words restricting it"],
    "12.5": ["the imported consignment or goods concerned",
             "the value at or below which duty or tax is not charged, or the removal of that exemption"],
    "12.6": ["the software, data or other electronic transmission concerned",
             "the customs duty, tariff heading or border charge on it"],
    "12.7": ["the domain name or its registrant concerned",
             "the residence, office, local domain or other requirement"],
    "12.8": ["the foreign or non-resident online provider concerned",
             "the local representative, agent or contact point it must have"],
}
