"""A stand-in for the three PubChem services the GtoPdb tools read.

Recorded from the live services on 2026-12-25, with the matching behaviour that
matters for these tools: PubChem's compound-target table matches a filter as
TEXT, so a filter on a gene symbol also returns other genes' rows and the tool
has to narrow it itself; Entrez matches a ligand by indexed field.
"""

import json
from typing import Any, Dict, List

# One row per interaction, as "consolidatedcompoundtarget" returns them.
ROWS: List[Dict[str, str]] = [
    {
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "5291",
        "cmpdname": "Imatinib",
        "srccmpd": "5687",
        "synonym": "imatinib",
        "srctarget": "1797",
        "srctargetname": "epidermal growth factor receptor",
        "protacxn": "P00533",
        "protname": "Epidermal growth factor receptor",
        "genename": "EGFR",
        "taxname": "Homo sapiens (human)",
        "action": "Inhibition",
        "actname": "pIC50",
        "actvalue": "5.2",
        "pmids": "11752352|12040135",
    },
    {
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "2244",
        "cmpdname": "Aspirin",
        "srccmpd": "4139",
        "synonym": "aspirin",
        "srctarget": "1375",
        "srctargetname": "COX-1",
        "protacxn": "P23219",
        "protname": "Prostaglandin G/H synthase 1",
        "genename": "PTGS1",
        "taxname": "Homo sapiens (human)",
        "action": "Inhibition",
        "actname": "pIC50",
        "actvalue": "3.25",
        "pmids": "7947975",
    },
    {
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "2244",
        "cmpdname": "Aspirin",
        "srccmpd": "4139",
        "synonym": "aspirin",
        "srctarget": "1376",
        "srctargetname": "COX-2",
        "protacxn": "P35354",
        "protname": "Prostaglandin G/H synthase 2",
        "genename": "PTGS2",
        "taxname": "Homo sapiens (human)",
        "action": "Inhibition",
        "actname": "pIC50",
        "actvalue": "5.62",
        "pmids": "7947975",
    },
    {
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "5202",
        "cmpdname": "Serotonin",
        "srccmpd": "5",
        "synonym": "5-hydroxytryptamine",
        "srctarget": "1",
        "srctargetname": "5-HT1A receptor",
        "protacxn": "P08908",
        "protname": "5-hydroxytryptamine receptor 1A",
        "genename": "HTR1A",
        "taxname": "Homo sapiens (human)",
        "action": "Full agonist",
        "actname": "pKi",
        "actvalue": "9.1 - 9.7",
        "pmids": "7925326",
    },
    {
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "60795",
        "cmpdname": "Risperidone",
        "srccmpd": "47",
        "synonym": "risperidone",
        "srctarget": "1",
        "srctargetname": "5-HT1A receptor",
        "protacxn": "P19327",
        "protname": "5-hydroxytryptamine receptor 1A",
        "genename": "Htr1a",
        "taxname": "Rattus norvegicus (Norway rat)",
        "action": "Antagonist",
        "actname": "pKi",
        "actvalue": "6.2",
        "pmids": "8201613",
    },
    {
        # No affinity unit at all: 2,749 of the live rows are like this.
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY",
        "cid": "5311",
        "cmpdname": "Gas6",
        "srccmpd": "4935",
        "synonym": "growth arrest specific protein 6",
        "srctarget": "1835",
        "srctargetname": "AXL receptor tyrosine kinase",
        "protacxn": "P30530",
        "protname": "Tyrosine-protein kinase receptor UFO",
        "genename": "AXL",
        "taxname": "Homo sapiens (human)",
        "actvalue": "8",
        "pmids": "8939948",
    },
    {
        # Another source deposits in the same table; a dsn filter is text too.
        "dsn": "IUPHAR/BPS Guide to PHARMACOLOGY (retired records)",
        "cid": "9999",
        "cmpdname": "not GtoPdb",
        "srccmpd": "1",
        "synonym": "not GtoPdb",
        "srctarget": "1",
        "srctargetname": "5-HT1A receptor",
        "protacxn": "P08908",
        "protname": "5-hydroxytryptamine receptor 1A",
        "genename": "HTR1A",
        "taxname": "Homo sapiens (human)",
        "action": "Agonist",
        "actname": "pKi",
        "actvalue": "1",
        "pmids": "",
    },
]

# Substance records, as esummary returns them for db=pcsubstance.
SUBSTANCES: Dict[str, Dict[str, Any]] = {
    "100": {
        "sid": "178100961",
        "sourceid": "4139",
        "synonymlist": ["aspirin", "ACETYLSALICYLIC ACID", "GTPL4139"],
        "compoundidlist": ["2244"],
        "commentlist": [
            "gtopdb_approved: yes",
            "gtopdb_synthetic_organic: yes",
            "gtopdb_who: yes",
            "gtopdb_clinical_use: Aspirin is used to treat pain.",
            "IUPHAR/BPS Guide to Pharmacology (GtoPdb) Comment: The prototypical"
            " cyclooxygenase inhibitor.",
        ],
    },
    "101": {
        "sid": "178100962",
        "sourceid": "9724",
        "synonymlist": ["Semaglutide", "GTPL9724"],
        "compoundidlist": ["56843331"],
        "commentlist": ["gtopdb_approved: yes", "gtopdb_peptide: yes"],
    },
    "102": {
        # No type tag and no compound: about a quarter and 3,000 of the live set.
        "sid": "178100963",
        "sourceid": "13048",
        "synonymlist": ["ARMETL1", "GTPL13048"],
        "compoundidlist": [],
        "commentlist": [],
    },
    "103": {
        "sid": "178100964",
        "sourceid": "5687",
        "synonymlist": ["imatinib", "GTPL5687"],
        "compoundidlist": ["5291"],
        "commentlist": ["gtopdb_approved: yes", "gtopdb_synthetic_organic: yes"],
    },
    "104": {
        "sid": "178100965",
        "sourceid": "7093",
        "synonymlist": ["oxycodone", "GTPL7093"],
        "compoundidlist": ["5284603"],
        "commentlist": ["gtopdb_approved: yes", "gtopdb_withdrawn: yes"],
    },
    "105": {
        "sid": "178100966",
        "sourceid": "5",
        "synonymlist": ["serotonin", "5-HT", "GTPL5"],
        "compoundidlist": ["5202"],
        "commentlist": ["gtopdb_metabolite: yes"],
    },
}

# PubChem's computed properties, by CID.
PROPERTIES: Dict[str, Dict[str, Any]] = {
    "2244": {
        "CID": 2244,
        "SMILES": "CC(=O)OC1=CC=CC=C1C(=O)O",
        "InChI": "InChI=1S/C9H8O4/c1-6(10)13-8-5-3-2-4-7(8)9(11)12/h2-5H,1H3",
        "InChIKey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
        "IUPACName": "2-acetyloxybenzoic acid",
        "MolecularWeight": "180.16",
        "XLogP": 1.2,
        "TPSA": 63.6,
        "HBondDonorCount": 1,
        "HBondAcceptorCount": 4,
        "RotatableBondCount": 3,
    },
    "56843331": {
        "CID": 56843331,
        "SMILES": "CC[C@H](C)[C@@H](C(=O)N)N",
        "InChI": "InChI=1S/C187",
        "InChIKey": "DLSWIYLPEUIQAV-CCHJCNDSSA-N",
        "IUPACName": "a long peptide name",
        "MolecularWeight": "4113.6",
        "XLogP": None,
        "TPSA": 1654.0,
        "HBondDonorCount": 63,
        "HBondAcceptorCount": 59,
        "RotatableBondCount": 141,
    },
    "5291": {
        "CID": 5291,
        "SMILES": "CC1=C(C=C(C=C1)NC(=O)C2=CC=C(C=C2)CN3CCN(CC3)C)NC4=NC=CC(=N4)C5=CN=CC=C5",
        "InChI": "InChI=1S/C29H31N7O",
        "InChIKey": "KTUFNOKKBVMGRW-UHFFFAOYSA-N",
        "IUPACName": "imatinib",
        "MolecularWeight": "493.6",
        "XLogP": 3,
        "TPSA": 86.3,
        "HBondDonorCount": 2,
        "HBondAcceptorCount": 7,
        "RotatableBondCount": 7,
    },
    "5202": {
        "CID": 5202,
        "SMILES": "C1=CC2=C(C=C1O)C(=CN2)CCN",
        "InChI": "InChI=1S/C10H12N2O",
        "InChIKey": "QZAYGJVTTNCVMB-UHFFFAOYSA-N",
        "IUPACName": "3-(2-aminoethyl)-1H-indol-5-ol",
        "MolecularWeight": "176.21",
        "XLogP": 0.2,
        "TPSA": 62.0,
        "HBondDonorCount": 3,
        "HBondAcceptorCount": 3,
        "RotatableBondCount": 2,
    },
}


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


def _matches(row, column, value):
    """PubChem matches a filter as text, not as an exact value."""
    if column == "*":
        return any(str(value).lower() in str(v).lower() for v in row.values())
    return str(value).lower() in str(row.get(column, "")).lower()


def _table(query):
    where = query.get("where") or {}
    rows = [
        row
        for row in ROWS
        if all(
            _matches(row, column, value)
            for clause in where.get("ands") or []
            for column, value in clause.items()
        )
        and (
            not where.get("ors")
            or any(
                _matches(row, column, value)
                for clause in where["ors"]
                for column, value in clause.items()
            )
        )
    ]
    start = int(query.get("start", 1)) - 1
    picked = rows[start : start + int(query.get("limit", 1000))]
    columns = [c.strip() for c in query.get("select", "").split(",")]
    return {
        "SDQOutputSet": [
            {
                "status": {"code": 0},
                "totalCount": len(rows),
                "rows": [{c: row[c] for c in columns if c in row} for row in picked],
            }
        ]
    }


def _esearch(term):
    found = []
    for uid, record in SUBSTANCES.items():
        keep = True
        for part in term.split(" AND "):
            part = part.strip().strip("()")
            if "[SourceName]" in part:
                continue
            words = [w.strip() for w in part.split(" OR ")]
            if not any(_substance_matches(record, word) for word in words):
                keep = False
                break
        if keep:
            found.append(uid)
    return found


def _substance_matches(record, condition):
    value, _, field = condition.strip().partition("[")
    value = value.strip('"').lower()
    field = field.rstrip("]")
    if field == "SourceID":
        return record["sourceid"] == value
    if field == "Comment":
        return any(c.lower().startswith(value) for c in record["commentlist"])
    if field in ("Synonym", "CompleteSynonym"):
        names = [s.lower() for s in record["synonymlist"]]
        if value.endswith("*"):
            return any(name.startswith(value[:-1]) for name in names)
        return any(value in name.split() or value == name for name in names)
    raise AssertionError(f"unexpected Entrez field: {condition}")


def install(monkeypatch, module, failing=None):
    """Point *module*'s HTTP helper at this stand-in.

    ``failing`` names a service ('table', 'esearch', 'esummary', 'properties')
    that answers HTTP 500, for checking what the tools say when one is down.
    """

    calls = []

    def request(session, method, url, **kwargs):
        params = kwargs.get("params") or {}
        data = kwargs.get("data") or {}
        calls.append(url)
        assert "guidetopharmacology.org" not in url, (
            "GtoPdb's own site needs a login; nothing may be fetched from it"
        )
        if url.endswith("sphinxql.cgi"):
            if failing == "table":
                return FakeResponse("upstream error", 500)
            return FakeResponse(_table(json.loads(params["query"])))
        if url.endswith("esearch.fcgi"):
            if failing == "esearch":
                return FakeResponse("upstream error", 500)
            found = _esearch(data["term"])
            start = int(data.get("retstart") or 0)
            return FakeResponse(
                {
                    "esearchresult": {
                        "count": str(len(found)),
                        "idlist": found[start : start + int(data.get("retmax") or 20)],
                    }
                }
            )
        if url.endswith("esummary.fcgi"):
            if failing == "esummary":
                return FakeResponse("upstream error", 500)
            uids = str(data["id"]).split(",")
            return FakeResponse(
                {"result": {uid: SUBSTANCES[uid] for uid in uids if uid in SUBSTANCES}}
            )
        if "/property/" in url:
            if failing == "properties":
                return FakeResponse("upstream error", 500)
            cids = str(data["cid"]).split(",")
            return FakeResponse(
                {
                    "PropertyTable": {
                        "Properties": [
                            PROPERTIES[cid] for cid in cids if cid in PROPERTIES
                        ]
                    }
                }
            )
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(module, "request_with_retry", request)
    return calls
