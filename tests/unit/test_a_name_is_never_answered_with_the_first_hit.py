"""A name lookup answers with the record of that name, or names the candidates.

Each of these tools took the first hit of a text search as the record asked for:
DrugCentral answered "insulin" with insulin degludec, DepMap "HCC" with the cell
line HCC-15, Open Targets "CD3" with CD38. The records below are what the services
returned on 2026-12-27, cut to the fields the lookup reads.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.exact_match import NotOneRecord, the_one_named

pytestmark = pytest.mark.unit


def _resp(payload, status=200):
    response = MagicMock(status_code=status, ok=status < 400, url="https://x.test")
    response.json.return_value = payload
    return response


def _pick(name, records):
    return the_one_named(
        name,
        records,
        (lambda r: [r["name"]], lambda r: r.get("synonyms", [])),
        id_of=lambda r: r["id"],
        describe=lambda r: f"{r['name']} ({r['id']})",
        what="things",
        pass_instead="Pass the id.",
    )


# ---------- the rule itself ----------


def test_the_own_name_wins_over_another_record_s_synonym():
    records = [
        {"id": 1, "name": "PRSS8", "synonyms": ["CAP1"]},
        {"id": 2, "name": "CAP1"},
    ]
    assert _pick("cap1", records) == (records[1], 0)


def test_a_synonym_of_two_records_is_refused_with_both():
    records = [
        {"id": 1, "name": "GLI2", "synonyms": ["THP"]},
        {"id": 2, "name": "UMOD", "synonyms": ["THP"]},
    ]
    with pytest.raises(NotOneRecord, match=r"GLI2 \(1\); UMOD \(2\)\. Pass the id"):
        _pick("THP", records)


def test_part_of_a_name_is_refused_with_what_was_found():
    with pytest.raises(NotOneRecord, match=r"HCC-15 \(1\)"):
        _pick("HCC", [{"id": 1, "name": "HCC-15"}])


def test_one_record_found_twice_is_one_record():
    record = {"id": 1, "name": "A"}
    assert _pick("a", [record, dict(record)])[0] is record


def test_a_long_list_of_candidates_says_how_many_are_left_out():
    records = [{"id": i, "name": f"insulin {i}"} for i in range(13)]
    with pytest.raises(NotOneRecord, match="and 3 more"):
        _pick("insulin", records)


# ---------- DrugCentral ----------


def _drug(inn, inchikey=None, synonyms=()):
    return {
        "structures": {"inn": inn, "inchikey": inchikey},
        "synonyms": list(synonyms),
        "bioactivity": [],
    }


def _drugcentral(operation, name, hits, document=None):
    from tooluniverse.drugcentral_tool import DrugCentralTool

    tool = DrugCentralTool({"fields": {"operation": operation}})
    replies = [_resp({"hits": hits}), _resp(document or {})]
    with patch("tooluniverse.drugcentral_tool.requests.get", side_effect=replies) as g:
        return tool.run({"chem_id": name}), g


@pytest.mark.parametrize("operation", ["get_drug", "get_targets"])
def test_drugcentral_names_the_interferons_instead_of_taking_one(operation):
    hits = [
        {"_id": "a", "drugcentral": _drug("interferon alfa-2b")},
        {"_id": "b", "drugcentral": _drug("interferon beta-1b")},
    ]
    result, get = _drugcentral(operation, "interferon", hits)
    assert result["status"] == "error"
    assert "interferon alfa-2b; interferon beta-1b" in result["error"]
    assert get.call_count == 1


def test_drugcentral_takes_the_drug_that_has_the_name_as_a_synonym():
    human = _drug("insulin human", synonyms=["insulin", "regular insulin"])
    hits = [
        {"_id": "deg", "drugcentral": _drug("insulin degludec")},
        {"_id": "hum", "drugcentral": human},
    ]
    result, get = _drugcentral("get_drug", "insulin", hits, {"drugcentral": human})
    assert get.call_args.args[0].endswith("/chem/hum")
    assert result["data"]["name"] == "insulin human"
    assert result["metadata"]["name_match"]["matched_on"] == "synonym"


def test_drugcentral_finds_a_drug_that_shares_its_document():
    """Estradiol's document also holds polyestradiol phosphate."""
    shared = [_drug("polyestradiol phosphate", "P"), _drug("estradiol", "E")]
    hits = [
        {"_id": "cyp", "drugcentral": _drug("estradiol cypionate")},
        {"_id": "two", "drugcentral": shared},
    ]
    result, _ = _drugcentral("get_drug", "estradiol", hits, {"drugcentral": shared})
    assert (result["data"]["name"], result["data"]["inchikey"]) == ("estradiol", "E")


# ---------- cell lines ----------

_HCC = {
    "data": [
        {"id": "SIDM01072", "attributes": {"names": ["HCC-15", "HCC0015"]}},
        {"id": "SIDM00675", "attributes": {"names": ["HCC38"]}},
    ]
}


def _depmap():
    from tooluniverse.depmap_tool import DepMapTool

    return DepMapTool({"fields": {"operation": "get_cell_line"}})


def _passports():
    from tooluniverse.cell_model_passports_tool import CellModelPassportsTool

    return CellModelPassportsTool({"fields": {"operation": "get_sample_annotation"}})


@pytest.mark.parametrize("make", [_depmap, _passports])
def test_part_of_a_cell_line_s_name_is_refused(make):
    tool = make()
    with patch.object(tool, "_get", return_value=_resp(_HCC)) as get:
        result = tool.run({"model_name": "HCC"})
    assert result["status"] == "error"
    assert "HCC-15 (SIDM01072)" in result["error"]
    assert "HCC38 (SIDM00675)" in result["error"]
    assert get.call_count == 1


@pytest.mark.parametrize("make", [_depmap, _passports])
def test_a_second_name_of_the_cell_line_is_accepted(make):
    tool = make()
    model = _resp({"data": {"id": "SIDM01072", "attributes": {}}})
    with patch.object(tool, "_get", side_effect=[_resp(_HCC), model]) as get:
        assert tool.run({"model_name": "hcc0015"})["status"] == "success"
    assert "SIDM01072" in get.call_args.args[0]


# ---------- ChEMBL ----------


def test_chembl_names_the_molecules_a_partial_name_finds():
    from tooluniverse.chem_tool import ChEMBLRESTTool

    tool = ChEMBLRESTTool(
        {
            "name": "ChEMBL_get_drug_mechanisms",
            "fields": {"endpoint": "/mechanism.json"},
            "parameter": {"type": "object", "properties": {}},
        }
    )
    lispro = {"molecule_chembl_id": "CHEMBL1201538", "pref_name": "INSULIN LISPRO"}

    def answer(*_args, params=None, **_kwargs):
        partial = "pref_name__icontains" in params
        return _resp({"molecules": [lispro] if partial else []})

    with patch("tooluniverse.chem_tool.request_with_retry", side_effect=answer):
        with patch("tooluniverse.generic_drug_name._ask_rxnorm", return_value=[]):
            result = tool.run({"drug_name": "insulin"})
    assert result["status"] == "error"
    assert "INSULIN LISPRO (CHEMBL1201538)" in result["error"]


# ---------- Open Targets ----------


def _open_targets(arguments, hits, answer=None):
    from tooluniverse.graphql_tool import OpentargetTool

    tool = OpentargetTool(
        {
            "name": "t",
            "query_schema": "query ($ensemblId: String!, $efoId: String) {target}",
            "parameter": {"properties": {}},
        }
    )
    replies = [_resp({"data": {"search": {"hits": hits}}}), _resp({"data": answer})]
    with patch("tooluniverse.graphql_tool.requests.post", side_effect=replies) as post:
        return tool.run(arguments), post


def _target(ensembl, symbol, *synonyms):
    return {
        "id": ensembl,
        "name": symbol,
        "object": {"synonyms": [{"label": s} for s in synonyms]},
    }


@pytest.mark.parametrize("argument", ["gene_symbol", "ensemblId"])
def test_open_targets_does_not_answer_cd3_with_cd38(argument):
    hits = [_target("ENSG00000004468", "CD38", "T10")]
    result, post = _open_targets({argument: "CD3"}, hits)
    assert "CD38 (ENSG00000004468)" in result["error"]
    assert post.call_count == 1


def test_open_targets_names_every_gene_that_shares_a_synonym():
    hits = [
        _target("ENSG00000100030", "MAPK1", "p38"),
        _target("ENSG00000112062", "MAPK14", "p38"),
    ]
    result, _ = _open_targets({"gene_symbol": "p38"}, hits)
    assert "MAPK1 (ENSG00000100030); MAPK14 (ENSG00000112062)" in result["error"]


def test_open_targets_says_which_gene_a_synonym_led_to():
    hits = [_target("ENSG00000141736", "ERBB2", "HER2")]
    result, post = _open_targets(
        {"gene_symbol": "HER2"}, hits, {"target": {"id": "ENSG00000141736"}}
    )
    sent = post.call_args.kwargs["json"]["variables"]
    assert sent["ensemblId"] == "ENSG00000141736"
    assert "ENSG00000141736 (ERBB2)" in result["metadata"]["name_lookup_note"]


def test_open_targets_exact_disease_synonym_beats_a_related_one():
    def disease(identifier, name, relation):
        synonyms = [{"relation": relation, "terms": ["heart attack"]}]
        return {"id": identifier, "name": name, "object": {"diseaseSynonyms": synonyms}}

    hits = [
        disease("X_1", "chest pain", "hasRelatedSynonym"),
        disease("MONDO_0005068", "myocardial infarction", "hasExactSynonym"),
    ]
    _, post = _open_targets(
        {"ensemblId": "ENSG00000141736", "disease_name": "heart attack"},
        hits,
        {"target": {"id": "ENSG00000141736"}},
    )
    assert post.call_args.kwargs["json"]["variables"]["efoId"] == "MONDO_0005068"


# ---------- HumanBase ----------


def test_humanbase_leaves_out_an_ambiguous_gene_and_says_so():
    nx = pytest.importorskip("networkx")
    from tooluniverse.humanbase_tool import HumanBaseTool

    tool = HumanBaseTool({"name": "humanbase_ppi_analysis", "parameter": {}})
    hits = [
        {"symbol": "NFE2L2", "entrezgene": "4780", "alias": ["NRF2"]},
        {"symbol": "GABPA", "entrezgene": "2551", "alias": ["NRF2"]},
    ]
    with patch(
        "tooluniverse.humanbase_tool.requests.get", return_value=_resp({"hits": hits})
    ):
        result = tool.run({"gene_list": ["NRF2"], "tissue": "brain"})
        assert tool.get_entrez_ids(["gabpa"]) == ["2551"]
    assert "NFE2L2 (Entrez 4780); GABPA (Entrez 2551)" in result["error"]

    def one_left(genes, *_args):
        tool._unresolved = ["NRF2"]
        graph = nx.Graph()
        graph.add_node("TP53", entrez="7157", description="")
        return graph, []

    with patch.object(tool, "humanbase_ppi_retrieve", side_effect=one_left):
        result = tool.run({"gene_list": ["TP53", "NRF2"], "tissue": "brain"})
    assert result["status"] == "success"
    assert result["unresolved_genes"] == ["NRF2"]


# ---------- GEO ----------


@pytest.mark.parametrize(
    ("accession", "found", "uid"),
    [
        ("GSM48681", ["300048681"], "300048681"),
        ("GPL570", ["100010526", "100000570"], "100000570"),
        ("gse2553", ["200002553"], "200002553"),
        ("GDS562", ["562"], "562"),
    ],
)
def test_geo_reads_the_record_of_the_accession_itself(accession, found, uid):
    from tooluniverse.geo_tool import GEOGetDatasetInfo

    tool = GEOGetDatasetInfo({"name": "geo_get_dataset_info", "parameter": {}})
    replies = [
        {"status": "success", "data": {"esearchresult": {"idlist": found}}},
        {"status": "success", "data": {}},
    ]
    with patch.object(tool, "_make_request", side_effect=replies) as request:
        tool.run({"dataset_id": accession})
    assert f"{accession[:3].lower()}[ETYP]" in request.call_args_list[0].args[1]["term"]
    assert request.call_args.args[1]["id"] == uid


def test_geo_does_not_answer_a_platform_with_a_series():
    from tooluniverse.geo_tool import GEOGetDatasetInfo

    tool = GEOGetDatasetInfo({"name": "geo_get_dataset_info", "parameter": {}})
    series = {"status": "success", "data": {"esearchresult": {"idlist": ["200330745"]}}}
    with patch.object(tool, "_make_request", return_value=series) as request:
        result = tool.run({"dataset_id": "GPL570"})
    assert result["status"] == "error"
    assert request.call_count == 1


# ---------- openFDA labels ----------


def _labels(name, *pairs):
    from tooluniverse.fda_label_tool import _label_of

    labels = [{"brand_name": b, "generic_name": g} for b, g in pairs]
    return _label_of(name, labels)["brand_name"]


def test_a_label_of_another_insulin_is_not_the_insulin_label():
    with pytest.raises(NotOneRecord, match=r"ADMELOG \(INSULIN LISPRO\)"):
        _labels("insulin", ("ADMELOG", "INSULIN LISPRO"))


def test_a_brand_with_several_drugs_is_not_one_label():
    with pytest.raises(NotOneRecord, match="LIDOCAINE"):
        _labels(
            "tylenol",
            ("TYLENOL Extra Strength", "ACETAMINOPHEN"),
            ("Tylenol Precise Warming Pain Relieving", "LIDOCAINE"),
        )


@pytest.mark.parametrize(
    ("name", "brand", "generic"),
    [
        ("Eliquis", "ELIQUIS", "APIXABAN"),
        ("morphine", "MS Contin", "MORPHINE SULFATE"),
        ("metformin hydrochloride", "Glumetza", "METFORMIN"),
        ("basaglar", "BASAGLAR KwikPen", "INSULIN GLARGINE"),
    ],
)
def test_the_label_of_the_drug_is_still_found(name, brand, generic):
    other = ("COMBO", "OTHER DRUG AND ANOTHER")
    assert _labels(name, other, (brand, generic)) == brand


# ---------- IntAct ----------


def test_intact_returns_an_interaction_of_the_interactor_itself():
    from tooluniverse.intact_tool import IntActRESTTool

    def entry(identifier, a, b, texts):
        return {
            "id": identifier,
            "fields": {
                "molecule_a": [a[0]],
                "accession_a": [a[1]],
                "molecule_b": [b[0]],
                "accession_b": [b[1]],
                "description": texts,
            },
        }

    tool = IntActRESTTool({"name": "intact_get_interactor", "fields": {}})
    ide = ("IDE", "P14735")
    entries = [
        entry("1", ("INSR", "P06213"), ide, ["Insulin receptor", "Degrading enzyme"]),
        entry("2", ("INS", "P01308"), ide, ["Insulin", "Degrading enzyme"]),
    ]
    tool.session.get = MagicMock(
        return_value=_resp({"hitCount": 2, "entries": entries})
    )
    result = tool._use_ebi_search({"identifier": "insulin"}, "intact_get_interactor")
    assert result["data"]["id"] == "2"
    assert result["metadata"]["interactor"]["accession"] == "P01308"

    result = tool._use_ebi_search({"identifier": "glucagon"}, "intact_get_interactor")
    assert result["status"] == "error"
    assert "INSR (P06213" in result["error"]


def _interactor(*participants, name):
    from tooluniverse.intact_tool import _interactor_named

    entries = [
        {
            "id": accession,
            "molecule_a": gene,
            "accession_a": accession,
            "species_a": species,
            "interactor_descriptions": [text],
        }
        for gene, accession, species, text in participants
    ]
    interactor, others = _interactor_named(name, entries)
    return interactor["accession"], others


P53 = ("TP53", "P04637", "Homo sapiens", "Cellular tumor antigen p53")
TRANSCRIPT = ("TP53", "ENST00000269305", "Homo sapiens", "TP53-201")


def test_intact_gives_the_protein_and_names_its_other_forms():
    isoform = ("TP53", "P04637-1", "Homo sapiens", P53[3])
    second_entry = ("TP53", "Q1MSW8", "Homo sapiens", P53[3])
    assert _interactor(
        TRANSCRIPT, second_entry, isoform, P53, P53, P53, name="TP53"
    ) == ("P04637", ["ENST00000269305", "P04637-1", "Q1MSW8"])


@pytest.mark.parametrize(
    "other",
    [
        # Another species.
        ("TP53", "P13481", "Chlorocebus aethiops", P53[3]),
        # Another protein of the same gene, as p14ARF is of CDKN2A.
        ("TP53", "Q8N726", "Homo sapiens", "Tumor suppressor ARF"),
    ],
)
def test_intact_does_not_choose_between_two_proteins(other):
    with pytest.raises(NotOneRecord, match=rf"P04637.*{other[1]}"):
        _interactor(P53, TRANSCRIPT, other, name="TP53")


def _intact(rows, tool="intact_get_interactor", **arguments):
    """The tool's result and the EBI Search query it sent, for (id, gene,
    accession, taxon, species, description) rows interacting with nothing named."""
    from tooluniverse.intact_tool import IntActRESTTool

    entries = [
        {
            "id": f"{own_id}-EBI-1",
            "fields": {
                "molecule_a": [gene],
                "accession_a": [accession],
                "species_id_a": [taxid],
                "species_label_a": [species],
                "description": [text],
            },
        }
        for own_id, gene, accession, taxid, species, text in rows
    ]
    intact = IntActRESTTool({"name": tool, "fields": {}})

    def get(_, params, **__):
        rows = entries[: params.get("size")]
        page = _resp({"hitCount": len(entries), "entries": rows})
        page.headers = {"content-type": "text/html"}
        return page

    intact.session.get = MagicMock(side_effect=get)
    result = intact.run(arguments)
    params = intact.session.get.call_args.kwargs["params"]
    return result, params["query"]


HUMAN = ("EBI-2", "GAPDH", "P04406", "9606", "Homo sapiens", "Dehydrogenase")
RABBIT = ("EBI-3", "GAPDH", "P46406", "9986", "Oryctolagus cuniculus", "Dehydrogenase")
P16 = ("EBI-4", "CDKN2A", "P42771", "9606", "Homo sapiens", "Inhibitor 2A")
ARF = ("EBI-5", "CDKN2A", "Q8N726", "9606", "Homo sapiens", "Suppressor ARF")


@pytest.mark.parametrize("species", ["human", "Homo sapiens", 9606])
def test_intact_species_settles_a_name_of_several_species(species):
    result, query = _intact([RABBIT, HUMAN], identifier="GAPDH", species=species)
    assert result["metadata"]["interactor"]["accession"] == "P04406"
    assert query == "(GAPDH) AND (species_id_a:9606 OR species_id_b:9606)"


def test_intact_without_a_species_says_that_species_settles_it():
    result, _ = _intact([RABBIT, HUMAN], identifier="GAPDH")
    assert result["status"] == "error"
    assert "Pass species to settle it (9986 for Oryctolagus" in result["error"]
    assert "9606 for Homo sapiens" in result["error"]


@pytest.mark.parametrize("species", [{}, {"species": "human"}])
def test_intact_species_does_not_choose_between_two_proteins_of_it(species):
    # p16 is only on the 11th row, past the default page of 10.
    result, _ = _intact([ARF] * 10 + [P16], identifier="CDKN2A", **species)
    assert result["status"] == "error"
    assert "P42771" in result["error"] and "Q8N726" in result["error"]
    assert "Pass the accession" in result["error"]


def test_intact_reads_more_than_the_page_but_returns_the_page():
    result, _ = _intact([HUMAN] * 30, identifier="GAPDH", species="human", size=5)
    assert result["metadata"]["count"] == 5
    assert len(result["metadata"]["interaction_ids"]) == 5


def test_intact_finds_an_interactor_by_its_own_id():
    result, query = _intact([RABBIT, HUMAN], identifier="EBI-2")
    assert query == "id:EBI-2-EBI*"
    assert result["metadata"]["interactor"]["accession"] == "P04406"


@pytest.mark.parametrize(
    "tool", ["intact_get_interactions", "intact_get_interaction_network"]
)
def test_the_intact_lists_take_a_species(tool):
    result, query = _intact([HUMAN], tool, identifier="GAPDH", species="mouse")
    assert query == "(GAPDH) AND (species_id_a:10090 OR species_id_b:10090)"
    assert "species 10090" in result["metadata"]["note"]


def test_intact_yeast_is_the_strain_it_is_filed_under():
    _, query = _intact([], "intact_get_interactions_by_organism", taxid="yeast")
    assert "species_id_a:4932" in query and "species_id_a:559292" in query


# ---------- ProteomicsDB, SIGNOR, ClinVar, the disease profile ----------


def test_the_meltome_of_a_gene_is_that_of_its_reviewed_protein():
    from tooluniverse import proteomicsdb_meltome_tool as meltome

    def protein(pid, accession, database):
        return {
            "PROTEIN_ID": pid,
            "UNIQUE_IDENTIFIER": accession,
            "GENE_NAME": "GAPDH",
            "DATABASE": database,
        }

    proteins = [
        protein(18358, "E7EU54", "tr"),
        protein(51703, "P04406", "sp"),
        protein(394404, "P04406-2", "sp"),
    ]
    tool = meltome.ProteomicsDBGetProteinMeltomeTool({"name": "t", "parameter": {}})
    with patch.object(meltome, "_odata_get", side_effect=[proteins, []]):
        assert tool.run({"gene_symbol": "GAPDH"})["data"]["uniprot"] == "P04406"


def test_signor_does_not_take_the_first_of_the_genes_called_sip1():
    from tooluniverse import signor_tool

    def entry(accession, symbol):
        gene = {"geneName": {"value": symbol}, "synonyms": [{"value": "SIP1"}]}
        return {"primaryAccession": accession, "genes": [gene]}

    hits = {"results": [entry("Q99590", "SCAF11"), entry("O60315", "ZEB2")]}
    signor_tool._RESOLVED.clear()
    with patch.object(signor_tool.requests, "get", return_value=_resp(hits)):
        assert signor_tool._resolve_gene_to_uniprot("zeb2") == "O60315"
        with pytest.raises(NotOneRecord, match=r"SCAF11 \(Q99590\); ZEB2 \(O60315\)"):
            signor_tool._resolve_gene_to_uniprot("SIP1")
    signor_tool._RESOLVED.clear()


def _signor_resolves(name, mygene):
    """What the name resolves to when UniProt has it for GLI2 alone."""
    from tooluniverse import signor_tool

    gene = {"geneName": {"value": "GLI2"}, "synonyms": [{"value": "THP"}]}
    uniprot = _resp({"results": [{"primaryAccession": "P10070", "genes": [gene]}]})

    def get(url, **_):
        return uniprot if "uniprot" in url else mygene

    signor_tool._RESOLVED.clear()
    try:
        with patch.object(signor_tool.requests, "get", side_effect=get):
            return signor_tool._resolve_gene_to_uniprot(name)
    finally:
        signor_tool._RESOLVED.clear()


GLI2 = {"symbol": "GLI2", "alias": "THP", "uniprot": {"Swiss-Prot": "P10070"}}
UMOD = {"symbol": "UMOD", "alias": ["THP"], "uniprot": {"Swiss-Prot": "P07911"}}


@pytest.mark.parametrize("genes", [[UMOD], [GLI2, UMOD]])
def test_signor_does_not_take_a_synonym_ncbi_has_for_another_gene(genes):
    with pytest.raises(NotOneRecord, match=r"GLI2 \(P10070\).*UMOD \(P07911\)"):
        _signor_resolves("THP", _resp({"hits": genes}))


def test_signor_takes_a_synonym_of_one_gene_and_a_genes_own_name():
    assert _signor_resolves("THP", _resp({"hits": [GLI2]})) == "P10070"
    # MyGene also returns genes that only resemble the name.
    near = {"symbol": "UMOD", "alias": ["THP-1"]}
    assert _signor_resolves("THP", _resp({"hits": [near]})) == "P10070"
    # A gene's own symbol needs no second opinion.
    assert _signor_resolves("GLI2", _resp({}, status=500)) == "P10070"


def test_signor_says_so_when_a_synonym_could_not_be_checked():
    down = _resp({}, status=500)
    down.raise_for_status.side_effect = OSError("500")
    with pytest.raises(NotOneRecord, match=r"GLI2 \(P10070\), but .*not be checked"):
        _signor_resolves("THP", down)


def _find_rxcui(name, concepts):
    from tooluniverse import rxnorm_extended_tool as rxnorm

    def get(url, **_):
        for rxcui, title, tty in concepts:
            if url.endswith(f"/rxcui/{rxcui}/properties.json"):
                return _resp({"properties": {"name": title, "tty": tty}})
        return _resp({"idGroup": {"rxnormId": [c[0] for c in concepts]}})

    tool = rxnorm.RxNormExtendedTool({"fields": {"operation": "find_rxcui"}})
    with patch.object(rxnorm.requests, "get", side_effect=get):
        return tool.run({"drug_name": name})


def test_rxnorm_primary_is_not_the_first_of_several():
    porcine = ("235473", "heparin, porcine", "PIN")
    result = _find_rxcui("heparin", [porcine, ("5224", "heparin", "IN")])
    assert result["data"]["primary_rxcui"] == "5224"
    assert result["data"]["matches"][0]["name"] == "heparin, porcine"

    salt = ("221176", "trimethoprim sulfate", "PIN")
    result = _find_rxcui("TMP", [salt, ("10829", "trimethoprim", "IN")])
    assert result["data"]["primary_rxcui"] == "10829"

    result = _find_rxcui("X", [("1", "aspirin", "IN"), ("2", "warfarin", "IN")])
    assert result["data"]["primary_rxcui"] is None
    assert result["data"]["rxcuis"] == ["1", "2"]
    assert "none is chosen" in result["metadata"]["note"]


def test_clinvar_does_not_take_one_of_two_genes_with_the_alias():
    from tooluniverse.clinvar_tool import ClinVarSearchVariants

    tool = ClinVarSearchVariants({"name": "t", "parameter": {}})
    genes = {
        "4780": {"name": "NFE2L2", "otheraliases": "HEBP1, NRF2"},
        "2551": {"name": "GABPA", "otheraliases": "E4TF1A, NRF2"},
    }
    replies = [
        {"status": "success", "data": {"esearchresult": {"idlist": list(genes)}}},
        {"status": "success", "data": {"result": genes}},
    ]
    with patch.object(tool, "_make_request", side_effect=replies):
        with pytest.raises(NotOneRecord, match="NFE2L2.*GABPA"):
            tool._resolve_deprecated_gene_symbol("NRF2")


def test_the_disease_profile_takes_only_the_omim_number_of_the_disease():
    from tooluniverse.compound_disease_tool import CompoundDiseaseProfileTool

    tool = CompoundDiseaseProfileTool({"name": "t", "parameter": {}})
    entries = [
        {"mim_number": 603933, "title": "MICROVASCULAR COMPLICATIONS OF DIABETES"},
        {"mim_number": 607014, "title": "HURLER SYNDROME"},
    ]
    sections = {"omim": {"entries": entries}}
    profile = tool._build_profile("diabetes", sections)
    assert "omim" not in profile["identifiers"]
    profile = tool._build_profile("Hurler syndrome", sections)
    assert profile["identifiers"]["omim"] == 607014


def test_the_open_targets_name_query_asks_each_type_under_its_own_key():
    """Open Targets refuses one key with two shapes: a disease's synonyms are rows
    of terms, a drug's or gene's are labels."""
    from tooluniverse.graphql_tool import _OT_NAME_QUERY

    assert "diseaseSynonyms: synonyms { relation terms }" in _OT_NAME_QUERY
