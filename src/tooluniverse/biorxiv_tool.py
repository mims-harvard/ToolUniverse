import requests
from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool


@register_tool("BioRxivTool")
class BioRxivTool(BaseTool):
    """
    Get bioRxiv or medRxiv preprint metadata by DOI.

    This tool retrieves full metadata for a specific preprint using the bioRxiv API.
    For searching preprints by keywords, use EuropePMC_search_articles with 'SRC:PPR' filter instead.

    Arguments:
        doi (str): bioRxiv or medRxiv DOI (e.g., '10.1101/2023.12.01.569554' or '2023.12.01.569554')
        server (str): Server name - 'biorxiv' or 'medrxiv' (default: 'biorxiv')
    """

    def __init__(
        self,
        tool_config,
        base_url="https://api.biorxiv.org/details",
    ):
        super().__init__(tool_config)
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def run(self, arguments=None):
        arguments = arguments or {}
        doi = arguments.get("doi")
        # This class backs both BioRxiv_get_preprint and MedRxiv_get_preprint
        # (same "server" param, different registered default per tool config,
        # e.g. MedRxiv_get_preprint declares default "medrxiv"). Read the
        # per-instance declared default instead of hardcoding "biorxiv" for
        # both, or MedRxiv_get_preprint silently queries the wrong server
        # whenever the caller omits `server` (its enum only allows "medrxiv",
        # so a caller has no reason to think passing it explicitly matters).
        declared_default = (
            self.tool_config.get("parameter", {})
            .get("properties", {})
            .get("server", {})
            .get("default", "biorxiv")
        )
        server = arguments.get("server", declared_default)

        if not doi:
            return {
                "status": "error",
                "error": "`doi` parameter is required. Provide a bioRxiv DOI like '10.1101/2023.12.01.569554' or '2023.12.01.569554'.",
                "data": None,
            }

        # Validate server
        if server not in ("biorxiv", "medrxiv"):
            return {
                "status": "error",
                "error": f"Invalid server '{server}'. Must be 'biorxiv' or 'medrxiv'.",
                "data": None,
            }

        # Normalize DOI - allow partial DOIs like "2023.12.01.569554"
        doi = str(doi).strip()
        if not doi.startswith("10.1101/"):
            doi = f"10.1101/{doi}"

        # API format: /details/{server}/{doi}/na/json
        url = f"{self.base_url}/{server}/{doi}/na/json"

        try:
            resp = request_with_retry(
                self.session, "GET", url, timeout=10, max_attempts=2
            )

            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"Preprint not found with DOI: {doi}. Check the DOI is correct and the paper exists on {server}.",
                    "data": None,
                }

            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"{server} API returned status {resp.status_code}",
                    "reason": resp.reason,
                    "data": None,
                }

            data = resp.json()
            collection = data.get("collection", [])

            if not collection:
                # The API answers HTTP 200 with
                # {"messages":[{"status":"no posts found"}],"collection":[]}
                # both for a DOI that does not exist and for a real preprint
                # asked of the other server -- measured live for
                # 10.1101/2020.03.30.015008 against medrxiv. "No data returned"
                # read like an outage; name both causes instead.
                other = "medrxiv" if server == "biorxiv" else "biorxiv"
                return {
                    "status": "error",
                    "error": (
                        f"{server} has no preprint with DOI {doi}. Either the "
                        f"DOI is wrong, or the preprint is on {other} -- the "
                        f"two servers share the 10.1101 prefix but not the "
                        f"index, so retry with server='{other}'."
                    ),
                    "data": None,
                }

            # /details/ returns one entry per posted version, oldest first.
            # collection[0] is therefore v1: for 10.1101/622803, which has four
            # versions, it reports version 1 dated 2019-04-29 while the current
            # version is 4, dated 2020-12-15 -- and `url` (which carries no
            # version) resolves to that newest one, so row and link disagreed.
            # Answer with the newest version and list the rest.
            def _version_number(entry):
                try:
                    return int(str(entry.get("version") or "0").strip())
                except (TypeError, ValueError):
                    return 0

            versions = sorted(collection, key=_version_number)
            item = versions[-1]

            # Parse authors string into list
            authors_str = item.get("authors", "")
            if isinstance(authors_str, str) and authors_str:
                authors = [a.strip() for a in authors_str.split(";") if a.strip()]
            else:
                authors = []

            # Build response with comprehensive metadata
            doi_val = item.get("doi")
            # bioRxiv writes the string "NA" where a preprint has no journal
            # publication -- 10 of the 30 records in the 2024-06-01..03 batch.
            # Passed through, it reads as the published DOI itself.
            published = item.get("published")
            published = (
                published if published and str(published).strip() != "NA" else None
            )
            result = {
                "doi": doi_val,
                "title": item.get("title"),
                "authors": authors,
                "author_corresponding": item.get("author_corresponding"),
                "author_corresponding_institution": item.get(
                    "author_corresponding_institution"
                ),
                "abstract": item.get("abstract"),
                "date": item.get("date"),
                "version": item.get("version"),
                "version_count": len(versions),
                "first_posted": versions[0].get("date"),
                "all_versions": [
                    {"version": v.get("version"), "date": v.get("date")}
                    for v in versions
                ],
                "type": item.get("type"),
                "license": item.get("license"),
                "category": item.get("category"),
                "published": published,
                "url": f"https://www.{server}.org/content/{doi_val}"
                if doi_val
                else None,
                "pdf_url": f"https://www.{server}.org/content/{doi_val}.full.pdf"
                if doi_val
                else None,
                "xml_url": item.get("jatsxml"),
                "server": server,
            }

            return {"status": "success", "data": result}

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": f"Network error retrieving preprint: {str(e)}",
                "data": None,
            }
        except ValueError:
            return {
                "status": "error",
                "error": f"{server} API returned invalid JSON response",
                "data": None,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to retrieve preprint: {str(e)}",
                "data": None,
            }
