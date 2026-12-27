"""
Dbfetch Database Retrieval Tool

This tool provides access to Dbfetch service for retrieving database entries
from multiple databases (UniProt, PDB, etc.) in various formats.
"""

import copy
import time
import requests
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Tuple
from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import hoist_error

# Dbfetch's metadata document is one 16 kB file describing every database it
# serves, and it is slow: 26 s on a good measure and over the 120 s read
# timeout on a bad one. It changes about as often as EBI adds a database, so
# both tools that read it share one parsed copy for an hour instead of
# fetching it again per call.
_DATABASE_INFO_TTL = 3600.0
_database_info_cache: Dict[str, Any] = {"fetched_at": 0.0, "databases": None}


def _cached_database_info():
    """The parsed document if a fresh copy is held, else None."""
    if _database_info_cache["databases"] is None:
        return None
    if time.monotonic() - _database_info_cache["fetched_at"] > _DATABASE_INFO_TTL:
        return None
    return _database_info_cache["databases"]


# Namespace on the Dbfetch metadata document served at
# https://www.ebi.ac.uk/Tools/dbfetch/dbfetch/dbfetch.databases
_DBFETCH_NS = "{http://www.ebi.ac.uk/Tools/dbfetch/schema/DbfetchInformation}"


def _text(el, tag: str) -> str:
    """Return the stripped text of a direct child element, or ''."""
    child = el.find(_DBFETCH_NS + tag)
    if child is not None and child.text:
        return child.text.strip()
    return ""


def _parse_databases(xml_text: str) -> List[Dict[str, Any]]:
    """Parse the Dbfetch databaseInfoList document into a list of records.

    Each record carries the database's own name, the formats it actually
    accepts and its default format -- the information the old static lists
    only approximated and in several cases got wrong.
    """
    root = ET.fromstring(xml_text)
    out: List[Dict[str, Any]] = []
    for db in root.findall(_DBFETCH_NS + "databaseInfo"):
        formats: List[str] = []
        fil = db.find(_DBFETCH_NS + "formatInfoList")
        if fil is not None:
            for fmt in fil.findall(_DBFETCH_NS + "formatInfo"):
                name = _text(fmt, "name")
                if name:
                    formats.append(name)
        aliases: List[str] = []
        alias_list = db.find(_DBFETCH_NS + "aliasList")
        if alias_list is not None:
            for alias in alias_list.findall(_DBFETCH_NS + "alias"):
                if alias.text and alias.text.strip():
                    aliases.append(alias.text.strip())
        out.append(
            {
                "name": _text(db, "name"),
                "display_name": _text(db, "displayName"),
                "description": _text(db, "description"),
                "default_format": _text(db, "defaultFormat"),
                "formats": formats,
                "aliases": aliases,
            }
        )
    return out


@register_tool("DbfetchRESTTool")
class DbfetchRESTTool(BaseTool):
    """
    Dbfetch REST API tool.
    Generic wrapper for Dbfetch API endpoints defined in dbfetch_tools.json.
    """

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.base_url = "https://www.ebi.ac.uk/Tools/dbfetch/dbfetch"
        self.session = requests.Session()
        self.session.headers.update({"Accept": "*/*", "User-Agent": "ToolUniverse/1.0"})
        self.timeout = tool_config.get("timeout", 60)

    def _fetch_database_info(self) -> Tuple[List[Dict[str, Any]], bool]:
        """The databases, fetched at most hourly, and whether they were held.

        A caller gets its own copy: it may change the answer it was given.
        """
        cached = _cached_database_info()
        if cached is not None:
            return copy.deepcopy(cached), True
        response = self.session.get(
            self.base_url + "/dbfetch.databases", timeout=self.timeout
        )
        response.raise_for_status()
        databases = _parse_databases(response.text)
        if databases:
            _database_info_cache["databases"] = copy.deepcopy(databases)
            _database_info_cache["fetched_at"] = time.monotonic()
        return databases, False

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Build query parameters for Dbfetch API"""
        params = {"style": "raw"}  # Always use raw style
        tool_name = self.tool_config.get("name", "")

        if tool_name == "dbfetch_fetch_entry":
            params["db"] = args.get("db", "")
            params["id"] = args.get("id", "")
            params["format"] = args.get("format", "fasta")

        elif tool_name == "dbfetch_fetch_batch":
            params["db"] = args.get("db", "")
            ids = args.get("ids", "")
            # Convert list to comma-separated string
            if isinstance(ids, list):
                ids = ",".join(ids)
            params["id"] = ids
            params["format"] = args.get("format", "fasta")

        elif tool_name == "dbfetch_list_databases":
            # List databases - not supported via REST API, return static list
            return None

        elif tool_name == "dbfetch_list_formats":
            params["db"] = args.get("db", "")
            params["format"] = "default"
            params["style"] = "raw"

        return params

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Dbfetch API call"""
        try:
            params = self._build_params(arguments)
            tool_name = self.tool_config.get("name", "")

            # List the databases Dbfetch actually serves, read live from its
            # own metadata document rather than a hand-written subset.
            if tool_name == "dbfetch_list_databases":
                databases, from_cache = self._fetch_database_info()
                return {
                    "status": "success",
                    "count": len(databases),
                    "databases": databases,
                    "metadata": {
                        "source": "Dbfetch databaseInfoList (www.ebi.ac.uk)",
                        "served_from_cache": from_cache,
                        "cache_seconds": _DATABASE_INFO_TTL,
                    },
                }

            # List the formats a specific database actually accepts, read from
            # the same live metadata document (the old static list named
            # formats, e.g. embl/genbank for uniprotkb, that Dbfetch rejects).
            if tool_name == "dbfetch_list_formats":
                db = (arguments.get("db") or "").strip()
                if not db:
                    return hoist_error("Dbfetch list_formats requires a 'db' name.")
                databases, from_cache = self._fetch_database_info()
                db_lower = db.lower()
                match = None
                for entry in databases:
                    names = [entry.get("name", "").lower()] + [
                        a.lower() for a in entry.get("aliases", [])
                    ]
                    if db_lower in names:
                        match = entry
                        break
                if match is None:
                    available = ", ".join(sorted(e.get("name", "") for e in databases))
                    return hoist_error(
                        f"Unknown Dbfetch database '{db}'. Available databases: {available}"
                    )
                return {
                    "status": "success",
                    "db": match.get("name", db),
                    "default_format": match.get("default_format", ""),
                    "formats": match.get("formats", []),
                    "count": len(match.get("formats", [])),
                    "metadata": {
                        "source": "Dbfetch databaseInfoList (www.ebi.ac.uk)",
                        "served_from_cache": from_cache,
                        "cache_seconds": _DATABASE_INFO_TTL,
                    },
                }

            response = self.session.get(
                self.base_url, params=params, timeout=self.timeout
            )
            response.raise_for_status()

            # Dbfetch returns text (FASTA, XML, etc.) not JSON
            data = response.text

            # Check for error messages in response
            if data.startswith("ERROR") or "<!doctype html>" in data.lower():
                return hoist_error(f"Dbfetch API error: {data[:200]}")

            return {
                "status": "success",
                "data": data,
            }

        except requests.exceptions.Timeout:
            message = f"Dbfetch API error: no answer within {self.timeout}s; retry."
            if self.tool_config.get("name", "").startswith("dbfetch_list_"):
                message += (
                    " Its database metadata document is often slow, and once it "
                    "arrives it is reused for an hour."
                )
            return hoist_error(message)
        except requests.exceptions.RequestException as e:
            return hoist_error(f"Dbfetch API error: {str(e)}")
        except Exception as e:
            return hoist_error(f"Unexpected error: {str(e)}")
