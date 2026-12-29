"""
MetaCyc tool for ToolUniverse.

MetaCyc is a curated database of experimentally elucidated metabolic
pathways from all domains of life.

Website: https://metacyc.org/
BioCyc: https://biocyc.org/

BioCyc serves its web services (``getxml``, ``xmlquery``) openly: measured
2026-12-28, ten consecutive anonymous ``getxml?id=META:RXN-14500`` requests all
answered HTTP 200 with the same 3,688-byte record, and
``xmlquery?[x:x<-meta^^pathways]`` reported 4,438 pathways without a cookie.
Credentials are therefore optional -- they are used when supplied, because a
BioCyc account lifts the rate limits -- and the account wall is reported only
when BioCyc actually raises it.

BioCyc answers in Pathway Tools' ``ptools-xml``. Every record nests the objects
it is related to -- its curators, their institutions, the publications cited,
the taxa in a pathway's species range -- and each of those carries its own
``<common-name>``, ``<synonym>`` and ``frameid``. Reads are therefore scoped to
the DIRECT children of the requested object, never matched across the document.
"""

import re
import xml.etree.ElementTree as ET
from html import unescape
from urllib.parse import quote

import requests
from typing import Any, Dict, List, Optional
from .base_tool import BaseTool
from .credentials import has_credential_context
from .tool_registry import register_tool

BIOCYC_BASE_URL = "https://biocyc.org"
BIOCYC_API_URL = "https://websvc.biocyc.org"
BIOCYC_LOGIN_URL = f"{BIOCYC_API_URL}/credentials/login/"
_AUTH_WALL_ERROR = {
    "status": "error",
    "error": (
        "BioCyc refused this request without an account. "
        "Set BIOCYC_EMAIL and BIOCYC_PASSWORD environment variables. "
        "Register for free at https://biocyc.org/signup.shtml "
        "(or use the KEGG/Reactome tools, which need no account)."
    ),
    "retryable": False,
}

# ptools-xml marks a value that is a link to another object with a frameid
# attribute, and a scalar with element text.
_FRAMEID = "frameid"


def _frameid(element: Optional[ET.Element]) -> Optional[str]:
    return element.get(_FRAMEID) if element is not None else None


def _text(element: Optional[ET.Element]) -> Optional[str]:
    """The element's own text, without any nested element's text.

    ``<ec-number>EC-2.7.1.7<official>T</official></ec-number>`` is why: a
    regex that required the closing tag to follow the text matched no EC
    number at all for any reaction BioCyc marks as official.
    """
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _child_text(parent: Optional[ET.Element], tag: str) -> Optional[str]:
    """Text of the first DIRECT child named ``tag``."""
    if parent is None:
        return None
    return _text(parent.find(tag))


def _plain_text(value: Optional[str]) -> Optional[str]:
    """A curator comment with BioCyc's display markup removed.

    Comments are written for the BioCyc web page and carry anchors, <i> and
    <p>; the longest measured here is 24 KB of mostly markup.
    """
    if not value:
        return None
    stripped = re.sub(r"<[^>]+>", "", value)
    stripped = unescape(stripped)
    return re.sub(r"[ \t]*\n[ \t]*", "\n", stripped).strip() or None


def _children_text(parent: Optional[ET.Element], tag: str) -> List[str]:
    """Text of every DIRECT child named ``tag``, in order, deduplicated."""
    if parent is None:
        return []
    seen: Dict[str, None] = {}
    for child in parent.findall(tag):
        value = _text(child)
        if value:
            seen.setdefault(value, None)
    return list(seen)


def _linked_frameids(parent: Optional[ET.Element], *path: str) -> List[str]:
    """frameids of the objects linked under ``path``, deduplicated in order.

    ``_linked_frameids(pathway, "reaction-list", "Reaction")`` reads the
    pathway's own reaction list, as opposed to every frameid in the document --
    which for PWY-3861 also names the curator (``tissier``), their institution,
    the publication cited, the evidence code and eight NCBI taxa.
    """
    if parent is None:
        return []
    container, child = path
    seen: Dict[str, None] = {}
    for holder in parent.findall(container):
        for node in holder:
            if child in ("*", node.tag):
                value = node.get(_FRAMEID)
                if value:
                    seen.setdefault(value, None)
    return list(seen)


def _top_level(xml_text: str, tag: str, frameid: str) -> Optional[ET.Element]:
    """The requested object, as a direct child of <ptools-xml>.

    Matched on frameid when BioCyc returns several objects, so a record is
    never read out of a sibling it merely links to.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    candidates = [child for child in root if child.tag == tag]
    for candidate in candidates:
        if (candidate.get(_FRAMEID) or "").upper() == frameid.upper():
            return candidate
    return candidates[0] if candidates else None


def _dblinks(element: Optional[ET.Element]) -> List[Dict[str, Any]]:
    """The object's own cross-references, from its DIRECT <dblink> children."""
    if element is None:
        return []
    out: List[Dict[str, Any]] = []
    for link in element.findall("dblink"):
        database = _child_text(link, "dblink-db")
        identifier = _child_text(link, "dblink-oid")
        if not database and not identifier:
            continue
        out.append(
            {
                "database": database,
                "id": identifier,
                "url": _child_text(link, "dblink-URL"),
            }
        )
    return out


def _enzymes(reaction: Optional[ET.Element]) -> List[Dict[str, Any]]:
    """The enzymes that catalyse the reaction, from <enzymatic-reaction>."""
    if reaction is None:
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for holder in reaction.findall("enzymatic-reaction"):
        for enzrxn in holder.findall("Enzymatic-Reaction"):
            protein = enzrxn.find("enzyme/*")
            entry = {
                "enzymatic_reaction_id": enzrxn.get(_FRAMEID),
                "name": _child_text(enzrxn, "common-name"),
                "protein_id": _frameid(protein),
            }
            key = (entry["enzymatic_reaction_id"], entry["protein_id"])
            if key not in seen:
                seen.add(key)
                out.append(entry)
    return out


def _participants(reaction: Optional[ET.Element], side: str) -> List[Dict[str, Any]]:
    """One side of the reaction: <left> is the substrates, <right> the products."""
    if reaction is None:
        return []
    out: List[Dict[str, Any]] = []
    for holder in reaction.findall(side):
        for node in holder:
            frame = node.get(_FRAMEID)
            if not frame:
                continue
            out.append(
                {
                    "compound_id": frame,
                    "kind": node.tag,
                    "coefficient": _child_text(holder, "coefficient") or "1",
                    "compartment": _child_text(holder, "compartment"),
                }
            )
    return out


# BioCyc failing is not MetaCyc lacking the object. Kept apart so a caller is
# never told an object does not exist because a service was down.
_UPSTREAM_PREFIX = "UPSTREAM_FAILED:"


def _upstream_error(kind: str, object_id: str, marker: str) -> Dict[str, Any]:
    """BioCyc answered, but not with the record -- and not with 'no such thing'."""
    return {
        "status": "error",
        "error": (
            f"BioCyc could not serve {kind} {object_id}: {marker[len(_UPSTREAM_PREFIX) :]}. "
            "This is BioCyc failing, not MetaCyc answering that there is no such "
            "record; the same request may work later."
        ),
    }


@register_tool("MetaCycTool")
class MetaCycTool(BaseTool):
    """
    Tool for querying MetaCyc metabolic pathway database.

    MetaCyc provides:
    - Experimentally elucidated metabolic pathways
    - Enzymes and reactions
    - Metabolites and compounds
    - Pathway diagrams

    Uses BioCyc web services API. No account required; BIOCYC_EMAIL and
    BIOCYC_PASSWORD are used when set.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.parameter = tool_config.get("parameter", {})
        # Reused across calls so the BioCyc session cookie obtained at login is
        # carried on every subsequent web-service request.
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "ToolUniverse/MetaCyc"})
        self._logged_in = False

    def _ensure_login(self) -> Optional[Dict[str, Any]]:
        """Authenticate against BioCyc once per tool instance, if we can.

        Returns None when the session may proceed -- with the auth cookie if
        credentials were supplied, anonymously if they were not, since BioCyc's
        web services answer anonymous requests. Returns an error dict only when
        credentials were supplied and BioCyc rejected them: silently carrying on
        anonymously there would hide a typo in the account details.
        """
        if self._logged_in:
            return None

        email = self.credential("BIOCYC_EMAIL") or ""
        password = self.credential("BIOCYC_PASSWORD") or ""
        if not email or not password:
            return None

        try:
            resp = self.session.post(
                BIOCYC_LOGIN_URL,
                data={"email": email, "password": password},
                timeout=self.timeout,
            )
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"BioCyc login failed: {str(e)}"}

        # Wrong credentials -> HTTP 401 {"error": "no match for email and password"}.
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": (
                    "Invalid BioCyc credentials. Check BIOCYC_EMAIL and "
                    "BIOCYC_PASSWORD (register at https://biocyc.org/signup.shtml)."
                ),
            }

        self._logged_in = True
        return None

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute MetaCyc query based on operation type."""
        if has_credential_context():
            # An authenticated BioCyc session cookie is tenant-specific.
            self.session = requests.Session()
            self.session.headers.update({"User-Agent": "ToolUniverse/MetaCyc"})
            self._logged_in = False

        operation = arguments.get("operation", "")
        # Auto-fill operation from tool config const if not provided by user
        if not operation:
            operation = self.get_schema_const_operation()

        auth_error = self._ensure_login()
        if auth_error is not None:
            return auth_error

        if operation == "search_pathways":
            return self._search_pathways(arguments)
        elif operation == "get_pathway":
            return self._get_pathway(arguments)
        elif operation == "get_compound":
            return self._get_compound(arguments)
        elif operation == "get_reaction":
            return self._get_reaction(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Supported: search_pathways, get_pathway, get_compound, get_reaction",
            }

    def _fetch_biocyc_xml(self, object_id: str) -> Optional[str]:
        """Fetch BioCyc XML for a MetaCyc object using the web services API.

        Feature-84B-004/005: biocyc.org/getxml?META=ID returns HTML (wrong).
        websvc.biocyc.org/getxml?id=META:ID returns XML (correct).

        ``detail=full`` embeds curators, institutions, publications, evidence
        codes, taxa and regulation entries INSIDE the requested object, each
        with its own ``<common-name>``, ``<synonym>`` and ``frameid``. Reads are
        scoped to the object's DIRECT children for that reason; they must stay
        that way.
        """
        resp = self.session.get(
            f"{BIOCYC_API_URL}/getxml",
            params={"id": f"META:{object_id}", "detail": "full"},
            timeout=self.timeout,
        )
        # Detect BioCyc's authentication wall: it answers 307 to
        # /account-required.shtml, so requests lands there with status 200 and
        # a 56 kB HTML page. Measured live on 2026-12-29, when anonymous reads
        # that had answered minutes earlier were being refused: whether BioCyc
        # serves an anonymous read is not a stable property of the service.
        if "account-required" in resp.url:
            return "AUTH_REQUIRED"
        # Anything else that is not XML is BioCyc failing, not MetaCyc lacking
        # the object: a 500, a maintenance page or a proxy's error page all
        # used to come back as "not found", which says the object does not
        # exist. The caller can only tell the two apart if they are different
        # values.
        if resp.status_code != 200 or not resp.text.strip().startswith("<?xml"):
            return _UPSTREAM_PREFIX + (
                f"HTTP {resp.status_code}"
                if resp.status_code != 200
                else "a reply that is not XML"
            )
        return resp.text

    def _parse_pathway_hits(self, xml: str) -> List[Dict[str, str]]:
        """Extract (id, name) pairs from each <Pathway> element of a query result."""
        hits = []
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            return hits
        for pathway in root:
            if pathway.tag != "Pathway":
                continue
            frame = pathway.get(_FRAMEID)
            if not frame:
                continue
            name = _child_text(pathway, "common-name")
            hits.append({"pathway_id": frame, "name": name or frame})
        return hits

    def _search_pathways(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search MetaCyc for pathways whose name matches the query.

        Args:
            arguments: Dict containing:
                - query: Search query (pathway name or keyword)

        Uses the BioVelo xmlquery web service, which returns parseable XML (the
        public /META/search-query path serves an HTML page).
        """
        query = arguments.get("query", "")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}

        # BioVelo: every MetaCyc pathway whose common-name contains the query.
        # The containment operator is `~=`. Plain `~` is rejected outright --
        # "the right operand (i.e., attribute name) for '^' must be an
        # identifier" -- so the query returned num_results 0 with an <error>
        # block, which read as "this database has no such pathway".
        escaped = query.replace('"', "")
        biovelo = f'[x:x<-meta^^pathways,x^common-name ~= "{escaped}"]'

        try:
            # The BioVelo query is the query string itself, not the value of a
            # parameter. Sending it as params={"": query} put a leading "=" in
            # front of it, which BioVelo read as part of the expression and
            # rejected ("badly placed dyadic operator =") -- again answering
            # num_results 0.
            response = self.session.get(
                f"{BIOCYC_API_URL}/xmlquery?{quote(biovelo, safe='')}&detail=low",
                timeout=self.timeout,
            )
            # Only the account wall is the account wall. A 500 or a
            # maintenance page used to come back as "set BIOCYC_EMAIL and
            # BIOCYC_PASSWORD", sending the caller to register for an account
            # that would not have helped.
            if "account-required" in response.url:
                return _AUTH_WALL_ERROR
            xml = response.text
            if response.status_code != 200 or not xml.strip().startswith("<?xml"):
                return _upstream_error(
                    "the pathway search for",
                    repr(query),
                    _UPSTREAM_PREFIX
                    + (
                        f"HTTP {response.status_code}"
                        if response.status_code != 200
                        else "a reply that is not XML"
                    ),
                )
            # BioVelo reports a rejected query as num_results 0 plus an <error>
            # block. Returning that as an empty hit list reported a syntax
            # failure as an absence of pathways.
            upstream_error = re.search(r"<error>(.*?)</error>", xml, flags=re.DOTALL)
            if upstream_error:
                detail = " ".join(upstream_error.group(1).split())[:300]
                return {
                    "status": "error",
                    "error": f"BioCyc rejected the pathway query: {detail}",
                }

            hits = self._parse_pathway_hits(xml)
            return {
                "status": "success",
                "data": {"query": query, "results": hits},
                "metadata": {"source": "MetaCyc", "count": len(hits)},
            }

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_pathway(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get pathway details by MetaCyc pathway ID.

        Args:
            arguments: Dict containing:
                - pathway_id: MetaCyc pathway ID (e.g., PWY-5177)
        """
        pathway_id = arguments.get("pathway_id", "")
        if not pathway_id:
            return {
                "status": "error",
                "error": "Missing required parameter: pathway_id",
            }

        try:
            xml = self._fetch_biocyc_xml(pathway_id)
            if xml == "AUTH_REQUIRED":
                return _AUTH_WALL_ERROR
            if xml and xml.startswith(_UPSTREAM_PREFIX):
                return _upstream_error("pathway", pathway_id, xml)
            if xml is None:
                return {
                    "status": "error",
                    "error": f"Pathway not found: {pathway_id}",
                }

            pathway = _top_level(xml, "Pathway", pathway_id)
            if pathway is None:
                return {"status": "error", "error": f"Pathway not found: {pathway_id}"}

            reaction_ids = _linked_frameids(pathway, "reaction-list", "Reaction")
            sub_pathways = _linked_frameids(pathway, "reaction-list", "Pathway")
            return {
                "status": "success",
                "data": {
                    "pathway_id": pathway_id,
                    "name": _child_text(pathway, "common-name"),
                    "synonyms": _children_text(pathway, "synonym"),
                    "comment": _plain_text(_child_text(pathway, "comment")),
                    "reaction_ids": reaction_ids,
                    "sub_pathway_ids": sub_pathways,
                    "reaction_count": len(reaction_ids),
                    "parent_pathway_ids": _linked_frameids(
                        pathway, "parent", "Pathway"
                    ),
                    "url": f"{BIOCYC_BASE_URL}/META/NEW-IMAGE?type=PATHWAY&object={pathway_id}",
                    "diagram_url": f"{BIOCYC_BASE_URL}/META/NEW-IMAGE?type=PATHWAY&object={pathway_id}&detail-level=2",
                },
                "metadata": {"source": "MetaCyc", "pathway_id": pathway_id},
            }

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get compound details from MetaCyc.

        Args:
            arguments: Dict containing:
                - compound_id: MetaCyc compound ID (e.g., CPD-1)
        """
        compound_id = arguments.get("compound_id", "")
        if not compound_id:
            return {
                "status": "error",
                "error": "Missing required parameter: compound_id",
            }

        try:
            xml = self._fetch_biocyc_xml(compound_id)
            if xml == "AUTH_REQUIRED":
                return _AUTH_WALL_ERROR
            if xml and xml.startswith(_UPSTREAM_PREFIX):
                return _upstream_error("compound", compound_id, xml)
            if xml is None:
                return {
                    "status": "error",
                    "error": f"Compound not found: {compound_id}",
                }

            compound = _top_level(xml, "Compound", compound_id)
            if compound is None:
                return {
                    "status": "error",
                    "error": f"Compound not found: {compound_id}",
                }

            # BioCyc carries structure in a CML <molecule>: <formula concise>
            # and <string title='smiles'>. The weight was read from a
            # "molecular-weight-exp" tag that no compound record has, so it was
            # always null; the real tag is <molecular-weight>, and the formula,
            # SMILES, InChI and cross-references were never read at all.
            molecule = compound.find("cml/molecule")
            formula = None
            smiles = None
            if molecule is not None:
                node = molecule.find("formula")
                if node is not None:
                    formula = (node.get("concise") or "").strip() or None
                for node in molecule.findall("string"):
                    if node.get("title") == "smiles":
                        smiles = _text(node)
            return {
                "status": "success",
                "data": {
                    "compound_id": compound_id,
                    "name": _child_text(compound, "common-name"),
                    "synonyms": _children_text(compound, "synonym"),
                    "formula": formula,
                    "molecular_weight": _child_text(compound, "molecular-weight"),
                    "monoisotopic_molecular_weight": _child_text(
                        compound, "monoisotopic-mw"
                    ),
                    "smiles": smiles,
                    "inchi": _child_text(compound, "inchi"),
                    "inchi_key": _child_text(compound, "inchi-key"),
                    "cross_references": _dblinks(compound),
                    "url": f"{BIOCYC_BASE_URL}/compound?orgid=META&id={compound_id}",
                },
                "metadata": {"source": "MetaCyc", "compound_id": compound_id},
            }

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_reaction(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get reaction details from MetaCyc.

        Args:
            arguments: Dict containing:
                - reaction_id: MetaCyc reaction ID (e.g., RXN-14500)
        """
        reaction_id = arguments.get("reaction_id", "")
        if not reaction_id:
            return {
                "status": "error",
                "error": "Missing required parameter: reaction_id",
            }

        try:
            xml = self._fetch_biocyc_xml(reaction_id)
            if xml == "AUTH_REQUIRED":
                return _AUTH_WALL_ERROR
            if xml and xml.startswith(_UPSTREAM_PREFIX):
                return _upstream_error("reaction", reaction_id, xml)
            if xml is None:
                return {
                    "status": "error",
                    "error": f"Reaction not found: {reaction_id}",
                }

            reaction = _top_level(xml, "Reaction", reaction_id)
            if reaction is None:
                return {
                    "status": "error",
                    "error": f"Reaction not found: {reaction_id}",
                }

            return {
                "status": "success",
                "data": {
                    "reaction_id": reaction_id,
                    "name": _child_text(reaction, "common-name"),
                    "ec_numbers": _children_text(reaction, "ec-number"),
                    "synonyms": _children_text(reaction, "synonym"),
                    # The tool's own description promises substrates, products
                    # and enzymes; they are BioCyc's <left>, <right> and
                    # <enzymatic-reaction> and none of them was read.
                    "substrates": _participants(reaction, "left"),
                    "products": _participants(reaction, "right"),
                    "enzymes": _enzymes(reaction),
                    "reaction_direction": _child_text(reaction, "reaction-direction"),
                    "in_pathway_ids": _linked_frameids(
                        reaction, "in-pathway", "Pathway"
                    ),
                    "gibbs_free_energy_kcal_per_mol": _child_text(reaction, "gibbs-0"),
                    "cross_references": _dblinks(reaction),
                    "url": f"{BIOCYC_BASE_URL}/META/NEW-IMAGE?type=REACTION&object={reaction_id}",
                },
                "metadata": {"source": "MetaCyc", "reaction_id": reaction_id},
            }

        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}
