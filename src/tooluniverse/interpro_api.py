"""What a 404 from the InterPro REST API means, which is not always "no such entry".

Six tool families read ``https://www.ebi.ac.uk/interpro/api`` -- interpro,
interpro_entry, interpro_member_db, interpro_domain_arch, pfam and prosite --
and each turned a 404 into a sentence of the form "Not found: <what the caller
asked for>". Two things are wrong with that.

A search that matches nothing does not 404. The API answers 200 with
``{"count": 0, "results": []}``, so a 404 on a path carrying ``search=`` says
the endpoint did not serve the request at all. The weekly sweep of 2026-12-28
reported "Not found: zinc finger" and "Not found in Pfam/InterPro: zinc
finger" for exactly that, which reads as a statement about zinc fingers.

And a 404 on a record path is not proof either. The same run reported 404 for
``entry/interpro/IPR000719`` and ``entry/prosite?search=kinase`` and 408 for
two more; both URLs answered 200 in under a second from another network
minutes later. The InterPro API sheds load with 404 and 408 as well as 503,
so a single 404 on a well-formed accession is a reason to retry, not a
conclusion about the accession.
"""

_LOAD_NOTE = (
    "The InterPro API also answers 404 when it is shedding load, so this is "
    "not proof that the entry does not exist -- the same request often "
    "succeeds a minute later."
)


def not_found_message(url: str, asked_for: str = "", service: str = "InterPro") -> str:
    """The error text for a 404 from the InterPro API at ``url``.

    ``asked_for`` is the accession or query the caller gave, for the record
    case. ``service`` names the family in the message (InterPro, Pfam/InterPro,
    PROSITE) so the caller sees the tool they called.
    """
    if "search=" in url:
        return (
            f"{service} did not serve this search (HTTP 404). A search that "
            "matches nothing answers with an empty result set, not a 404, so "
            f"this says nothing about {asked_for or 'the query'}: the endpoint "
            "itself did not answer. Try again in a minute."
        )
    subject = f" for {asked_for}" if asked_for else ""
    return (
        f"{service} answered HTTP 404{subject}. Check the accession and, for a "
        f"member database, the database slug. {_LOAD_NOTE}"
    )
