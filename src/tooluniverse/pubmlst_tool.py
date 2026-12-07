# pubmlst_tool.py
"""
PubMLST REST API tools for ToolUniverse.

PubMLST (University of Oxford) hosts the reference allele and sequence-type
(ST) definitions for multilocus sequence typing (MLST), core-genome MLST and
other schemes, for about 90 bacterial and eukaryotic groups. Public
health labs use it to name the strain type of an isolate (for example
Neisseria meningitidis ST-11, the hypervirulent ST-11 clonal complex).

ToolUniverse had no MLST typing source. These tools list the databases and
schemes, read the alleles of a sequence type, and type a sequence (one
locus or a whole assembly) against a scheme.

API: https://rest.pubmlst.org (BIGSdb REST interface).

The read-only routes need no authentication: list_databases, list_schemes and
get_profile answer anonymously. Without a login, PubMLST serves only data
submitted on or before a cutoff date (2024-12-31 on 2026-11-18); a newer
record answers HTTP 403 with that notice, and the tools return the notice in
the error text.

``type_sequence`` needs authentication. Measured 2026-11-28: a POST to
``/db/pubmlst_neisseria_seqdef/schemes/1/sequence`` returns
``{"message": "Sequence queries require API authentication", "status": 401}``.
PubMLST protects sequence queries behind OAuth 1.0a (RFC 5849, HMAC-SHA1).
This tool signs them when the caller supplies a PubMLST personal API key as
four credentials -- PUBMLST_CONSUMER_KEY, PUBMLST_CONSUMER_SECRET,
PUBMLST_ACCESS_TOKEN and PUBMLST_ACCESS_SECRET -- obtained once from the
account's profile page plus the one-time browser authorization step
(https://bigsdb.readthedocs.io/en/latest/rest.html#authentication). The tool
exchanges them for a 12-hour session token itself and signs the query; no
interactive step runs here. ``PubMLST_type_sequence`` therefore declares
those four as ``required_api_keys`` and is gated off until they are set,
rather than spending a call to return a 401. The other three operations
(list_databases, list_schemes, get_profile) need no authentication.
"""

import base64
import hashlib
import hmac
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .credentials import has_credential_context
from .tool_registry import register_tool

PUBMLST_BASE_URL = "https://rest.pubmlst.org"

# The four OAuth 1.0a credentials a caller supplies for signed sequence
# queries. All four are needed; any missing one gates PubMLST_type_sequence.
_OAUTH_CREDENTIALS = (
    "PUBMLST_CONSUMER_KEY",
    "PUBMLST_CONSUMER_SECRET",
    "PUBMLST_ACCESS_TOKEN",
    "PUBMLST_ACCESS_SECRET",
)
# A PubMLST session token is valid for 12 hours; refresh a little early.
_SESSION_TTL = 12 * 3600
_SESSION_REFRESH_MARGIN = 300

# Profile keys that are links to curator records, not typing data.
_PROFILE_SKIP = {"alleles", "curator", "sender"}
# Partial-match keys worth returning. The full allele and flanking sequence
# are left out: for a whole assembly they make the answer megabytes long.
_PARTIAL_KEEP = (
    "allele",
    "identity",
    "length",
    "alignment",
    "mismatches",
    "gaps",
    "contig",
    "start",
    "end",
    "predicted_start",
    "predicted_end",
    "reverse",
)


def _pct(value: Any) -> str:
    """RFC 3986 percent-encoding, as OAuth 1.0a signing requires."""
    return quote(str(value), safe="~")


def _oauth_signature(
    method: str,
    url: str,
    oauth_params: Dict[str, str],
    consumer_secret: str,
    token_secret: str,
) -> str:
    """HMAC-SHA1 OAuth 1.0a signature for a request carrying only oauth params.

    PubMLST's OAuth routes take no query string, and the sequence POST carries
    its payload as a JSON body (which an HMAC-SHA1 signature base string does
    not cover), so the parameter string is built from ``oauth_params`` alone.
    """
    normalized = "&".join(
        f"{_pct(k)}={_pct(v)}"
        for k, v in sorted(oauth_params.items())
        if k != "oauth_signature"
    )
    base_string = "&".join([method.upper(), _pct(url), _pct(normalized)])
    signing_key = f"{_pct(consumer_secret)}&{_pct(token_secret)}"
    digest = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _authorization_header(
    method: str,
    url: str,
    consumer_key: str,
    consumer_secret: str,
    token: str,
    token_secret: str,
) -> str:
    """Build the ``Authorization: OAuth ...`` header for one signed request."""
    params = {
        "oauth_consumer_key": consumer_key,
        "oauth_token": token,
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_nonce": secrets.token_hex(16),
        "oauth_version": "1.0",
    }
    params["oauth_signature"] = _oauth_signature(
        method, url, params, consumer_secret, token_secret
    )
    return "OAuth " + ", ".join(
        f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(params.items())
    )


def _last(url: Any) -> str:
    """The last path segment of a PubMLST link ('.../loci/abcZ' -> 'abcZ')."""
    return str(url).rstrip("/").rsplit("/", 1)[-1]


def _locus_and_allele(url: str) -> Optional[tuple]:
    """('abcZ', '2') from '.../loci/abcZ/alleles/2'; None for other links."""
    parts = str(url).rstrip("/").split("/")
    if len(parts) >= 4 and parts[-2] == "alleles" and parts[-4] == "loci":
        return parts[-3], parts[-1]
    return None


class _PubMLSTError(Exception):
    """A PubMLST answer that the tool reports as an error."""


@register_tool("PubMLSTTool")
class PubMLSTTool(BaseTool):
    """
    Query PubMLST typing schemes and sequence-type definitions.

    Operations (``fields.operation`` in the tool config):

    - ``list_databases``: the organisms and their database names.
    - ``list_schemes``: the typing schemes of one database.
    - ``get_profile``: the alleles and clonal complex of one sequence type.
    - ``type_sequence``: allele numbers and sequence type of a DNA sequence.

    The first three need no authentication. ``type_sequence`` does, since
    2026-11-28 (HTTP 401 from PubMLST); see the module docstring.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "list_databases"
        )
        # database -> (session_token, session_secret, expiry_epoch).
        # Cached only outside a request credential context, so one tenant's
        # session token is never reused for another's request.
        self._session_tokens: Dict[str, Tuple[str, str, float]] = {}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Run the configured PubMLST operation."""
        arguments = arguments or {}
        operations = {
            "list_databases": self._list_databases,
            "list_schemes": self._list_schemes,
            "get_profile": self._get_profile,
            "type_sequence": self._type_sequence,
        }
        handler = operations.get(self.operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        try:
            return handler(arguments)
        except _PubMLSTError as e:
            return {"status": "error", "error": str(e)}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"PubMLST request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to PubMLST. Check network.",
            }
        except ValueError:
            return {"status": "error", "error": "PubMLST returned a non-JSON response"}
        except Exception as e:  # never raise out of run()
            return {"status": "error", "error": f"Error querying PubMLST: {e}"}

    # -- HTTP -------------------------------------------------------------

    def _request(self, method: str, path: str, body: Optional[dict] = None) -> Any:
        """GET or POST a PubMLST path; raise _PubMLSTError with its message."""
        url = f"{PUBMLST_BASE_URL}/{path.lstrip('/')}"
        if method == "POST":
            response = requests.post(url, json=body, timeout=self.timeout)
        else:
            response = requests.get(url, timeout=self.timeout)
        if response.status_code >= 400:
            self._raise_http(response)
        return response.json()

    def _raise_http(self, response: requests.Response, *, authed: bool = False) -> None:
        """Raise ``_PubMLSTError`` for a >= 400 response, naming the remedy."""
        message = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                message = payload.get("message")
        except ValueError:
            pass
        text = f"PubMLST returned HTTP {response.status_code}" + (
            f": {message}" if message else ""
        )
        # The upstream names the restriction but not the remedy, and the remedy
        # is the only part a caller cannot look up from this reply.
        if authed and response.status_code in (401, 403):
            text += (
                ". PubMLST rejected the supplied credentials: the access token "
                "may be revoked or may not cover this database. Re-check "
                "PUBMLST_CONSUMER_KEY, PUBMLST_CONSUMER_SECRET, "
                "PUBMLST_ACCESS_TOKEN and PUBMLST_ACCESS_SECRET, or re-authorize "
                "at https://bigsdb.readthedocs.io/en/latest/rest.html#authentication."
            )
        elif response.status_code == 401:
            text += (
                ". This route needs a registered PubMLST API account; request "
                "one at https://pubmlst.org/site-accounts. PubMLST_list_databases, "
                "PubMLST_list_schemes and PubMLST_get_profile need none, and "
                "get_profile gives the alleles of a known ST."
            )
        raise _PubMLSTError(text)

    # -- OAuth 1.0a (sequence queries) ------------------------------------

    def _oauth_credentials(self) -> Dict[str, str]:
        """The four PubMLST OAuth credentials, or an error naming the missing."""
        values = {name: self.credential(name) for name in _OAUTH_CREDENTIALS}
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise _PubMLSTError(
                "PubMLST sequence queries require authentication, which this "
                "tool signs with a PubMLST personal API key. Missing "
                "credential(s): " + ", ".join(missing) + ". Obtain the four "
                "values once from your PubMLST account profile plus the one-time "
                "browser authorization step "
                "(https://bigsdb.readthedocs.io/en/latest/rest.html#authentication) "
                "and set PUBMLST_CONSUMER_KEY, PUBMLST_CONSUMER_SECRET, "
                "PUBMLST_ACCESS_TOKEN and PUBMLST_ACCESS_SECRET. "
                "PubMLST_list_databases, PubMLST_list_schemes and "
                "PubMLST_get_profile need no authentication."
            )
        return values  # type: ignore[return-value]

    def _get_session_token(
        self, database: str, creds: Dict[str, str]
    ) -> Tuple[str, str]:
        """A 12-hour PubMLST session token (and secret), cached per database."""
        cached = self._session_tokens.get(database)
        if not has_credential_context() and cached and time.time() < cached[2]:
            return cached[0], cached[1]
        url = f"{PUBMLST_BASE_URL}/db/{database}/oauth/get_session_token"
        header = _authorization_header(
            "GET",
            url,
            creds["PUBMLST_CONSUMER_KEY"],
            creds["PUBMLST_CONSUMER_SECRET"],
            creds["PUBMLST_ACCESS_TOKEN"],
            creds["PUBMLST_ACCESS_SECRET"],
        )
        response = requests.get(
            url, headers={"Authorization": header}, timeout=self.timeout
        )
        if response.status_code >= 400:
            self._raise_http(response, authed=True)
        payload = response.json()
        token = payload.get("oauth_token") if isinstance(payload, dict) else None
        secret = (
            payload.get("oauth_token_secret") if isinstance(payload, dict) else None
        )
        if not token or not secret:
            raise _PubMLSTError(
                "PubMLST returned no session token for the supplied credentials"
            )
        if not has_credential_context():
            self._session_tokens[database] = (
                token,
                secret,
                time.time() + _SESSION_TTL - _SESSION_REFRESH_MARGIN,
            )
        return token, secret

    def _signed_post(
        self,
        path: str,
        body: Dict[str, Any],
        creds: Dict[str, str],
        token: str,
        token_secret: str,
    ) -> Any:
        """POST a PubMLST path signed with the session token; parse the reply."""
        url = f"{PUBMLST_BASE_URL}/{path.lstrip('/')}"
        header = _authorization_header(
            "POST",
            url,
            creds["PUBMLST_CONSUMER_KEY"],
            creds["PUBMLST_CONSUMER_SECRET"],
            token,
            token_secret,
        )
        response = requests.post(
            url, json=body, headers={"Authorization": header}, timeout=self.timeout
        )
        if response.status_code >= 400:
            self._raise_http(response, authed=True)
        return response.json()

    @staticmethod
    def _metadata(**extra: Any) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {"source": "PubMLST (rest.pubmlst.org)"}
        metadata.update({k: v for k, v in extra.items() if v is not None})
        return metadata

    def _resolve_database(self, arguments: Dict[str, Any]) -> str:
        """A seqdef database name from 'pubmlst_neisseria_seqdef' or 'neisseria'."""
        database = str(arguments.get("database") or "").strip()
        if not database:
            raise _PubMLSTError(
                "database is required, e.g. 'pubmlst_neisseria_seqdef' or the "
                "organism group 'neisseria'. PubMLST_list_databases lists them."
            )
        if database.endswith("_isolates"):
            raise _PubMLSTError(
                f"'{database}' is an isolates database. Typing schemes, profiles "
                "and sequence queries use the sequence-definition database, "
                f"e.g. '{database[: -len('_isolates')]}_seqdef'."
            )
        if database.startswith("pubmlst_") or "_seqdef" in database:
            return quote(database, safe="")
        groups = self._request("GET", "db")
        for group in groups if isinstance(groups, list) else []:
            if str(group.get("name", "")).lower() != database.lower():
                continue
            for db in group.get("databases") or []:
                if str(db.get("name", "")).endswith("_seqdef"):
                    return quote(db["name"], safe="")
        raise _PubMLSTError(
            f"No PubMLST sequence-definition database for '{database}'. "
            "Use PubMLST_list_databases to find the database name."
        )

    @staticmethod
    def _scheme_id(arguments: Dict[str, Any]) -> int:
        value = arguments.get("scheme_id")
        if value is None or value == "":
            return 1
        try:
            scheme_id = int(value)
        except (TypeError, ValueError):
            scheme_id = 0
        if scheme_id < 1 or isinstance(value, bool):
            raise _PubMLSTError("scheme_id must be a positive integer, e.g. 1 for MLST")
        return scheme_id

    # -- operations -------------------------------------------------------

    def _list_databases(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Organism groups with their sequence-definition and isolate databases."""
        groups = self._request("GET", "db")
        if not isinstance(groups, list):
            raise _PubMLSTError("PubMLST returned an unexpected database list")
        query = str(arguments.get("query") or "").strip().lower()
        rows: List[Dict[str, Any]] = []
        for group in groups:
            databases = group.get("databases") or []
            text = " ".join(
                [str(group.get("name", "")), str(group.get("description", ""))]
                + [str(db.get("description", "")) for db in databases]
            ).lower()
            if query and query not in text:
                continue
            names = [str(db.get("name", "")) for db in databases]
            seqdef = [n for n in names if n.endswith("_seqdef")]
            isolates = [n for n in names if n.endswith("_isolates")]
            rows.append(
                {
                    "group": group.get("name"),
                    "description": group.get("description"),
                    # e.g. "Authenticated access only" for rMLST
                    "long_description": group.get("long_description"),
                    "seqdef_database": seqdef[0] if seqdef else None,
                    "isolates_database": isolates[0] if isolates else None,
                    "databases": [
                        {"name": db.get("name"), "description": db.get("description")}
                        for db in databases
                    ],
                }
            )
        return {
            "status": "success",
            "data": rows,
            "metadata": self._metadata(
                total_groups=len(groups),
                returned=len(rows),
                query=query or None,
                note="Pass seqdef_database to PubMLST_list_schemes.",
            ),
        }

    def _list_schemes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Typing schemes of one sequence-definition database."""
        database = self._resolve_database(arguments)
        payload = self._request("GET", f"db/{database}/schemes")
        schemes = payload.get("schemes") if isinstance(payload, dict) else None
        if not isinstance(schemes, list):
            raise _PubMLSTError(f"PubMLST returned no scheme list for {database}")
        query = str(arguments.get("query") or "").strip().lower()
        rows = [
            {
                "scheme_id": int(_last(s.get("scheme"))),
                "description": s.get("description"),
            }
            for s in schemes
            if not query or query in str(s.get("description", "")).lower()
        ]
        return {
            "status": "success",
            "data": rows,
            "metadata": self._metadata(
                database=database,
                total_schemes=payload.get("records", len(schemes)),
                returned=len(rows),
                note="Scheme 1 is usually the 7-locus MLST scheme. Pass scheme_id "
                "to PubMLST_get_profile or PubMLST_type_sequence.",
            ),
        }

    def _get_profile(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Alleles and scheme fields (e.g. clonal complex) of one sequence type."""
        database = self._resolve_database(arguments)
        scheme_id = self._scheme_id(arguments)
        raw = arguments.get("st")
        st = "" if raw is None else str(raw).strip()
        if st.upper().startswith("ST"):
            st = st[2:].lstrip("-")
        if not st:
            raise _PubMLSTError("st is required, e.g. 11 for ST-11")
        if not st.isdigit():
            raise _PubMLSTError(f"st must be a sequence type number, not '{raw}'")
        payload = self._request(
            "GET", f"db/{database}/schemes/{scheme_id}/profiles/{st}"
        )
        if not isinstance(payload, dict):
            raise _PubMLSTError("PubMLST returned an unexpected profile")
        alleles: Dict[str, str] = {}
        for link in payload.get("alleles") or []:
            pair = _locus_and_allele(link)
            if pair:
                alleles[pair[0]] = pair[1]
        data = {k: v for k, v in payload.items() if k not in _PROFILE_SKIP}
        data["alleles"] = alleles
        return {
            "status": "success",
            "data": data,
            "metadata": self._metadata(
                database=database,
                scheme_id=scheme_id,
                locus_count=len(alleles),
            ),
        }

    def _type_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Exact allele matches and the sequence type of a DNA sequence."""
        database = self._resolve_database(arguments)
        scheme_id = self._scheme_id(arguments)
        sequence = str(arguments.get("sequence") or "").strip()
        if not sequence:
            raise _PubMLSTError(
                "sequence is required: DNA of one locus, or a FASTA of contigs"
            )
        partial = bool(arguments.get("partial_matches"))
        body: Dict[str, Any] = {"sequence": sequence}
        if partial:
            body["partial_matches"] = 1
        creds = self._oauth_credentials()
        token, token_secret = self._get_session_token(database, creds)
        payload = self._signed_post(
            f"db/{database}/schemes/{scheme_id}/sequence",
            body,
            creds,
            token,
            token_secret,
        )
        if not isinstance(payload, dict):
            raise _PubMLSTError("PubMLST returned an unexpected typing result")

        exact: Dict[str, List[str]] = {}
        for locus, matches in (payload.get("exact_matches") or {}).items():
            exact[locus] = [str(m.get("allele_id")) for m in matches or []]

        partial_rows: Dict[str, Dict[str, Any]] = {}
        for locus, match in (payload.get("partial_matches") or {}).items():
            # PubMLST lists every locus; loci with no hit come back as {}.
            if isinstance(match, dict) and match:
                partial_rows[locus] = {k: match[k] for k in _PARTIAL_KEEP if k in match}

        fields = payload.get("fields") or {}
        if fields:
            note = "A sequence type was assigned from the exact allele matches."
        elif exact or partial_rows:
            note = (
                "No sequence type assigned: not every locus of the scheme matched "
                "a known allele exactly, or the allele combination is not defined."
            )
        else:
            note = "No locus of this scheme matched the sequence."
            if not partial:
                note += " Set partial_matches=true to see the closest alleles."
        data: Dict[str, Any] = {
            "exact_matches": exact,
            "fields": fields,
        }
        if partial:
            data["partial_matches"] = partial_rows
        return {
            "status": "success",
            "data": data,
            "metadata": self._metadata(
                database=database,
                scheme_id=scheme_id,
                loci_matched=len(exact),
                note=note,
            ),
        }
