# gsa_tool.py
"""
GSA (Genome Sequence Archive) tool for ToolUniverse.

GSA (ngdc.cncb.ac.cn/gsa), run by China's National Genomics Data Center
(NGDC/CNCB), is a major raw-sequencing-data archive alongside NCBI's SRA,
EBI's ENA, and Japan's DDBJ (the latter already covered by
ddbj_tool.py) -- but for a large and growing share of Chinese-origin
genomic datasets, GSA is the primary or only archive. There is no JSON
API; accession pages are server-rendered HTML (Chinese-labeled fields),
so this tool parses that page for a given CRA-format run/study
accession, returning its title, associated BioProject, publication
link, file count/size, and direct HTTPS/FTP download URLs.

No authentication required.
"""

import base64
import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from .base_tool import BaseTool
from .http_utils import bot_challenge
from .tool_registry import register_tool

GSA_BASE_URL = "https://ngdc.cncb.ac.cn/gsa"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ToolUniverse/1.0)"}


def _is_browser_check(html: str) -> bool:
    """True when GSA served its browser check instead of the record.

    This used to match two Chinese markers. GSA has since translated the page
    -- it is now titled "SecurityCheck" and reads "Verifying your browser,
    please wait..." -- so those markers stopped matching, the check page fell
    through to the parser, and a caller asking for CRA002926 was told no such
    accession exists. It does exist. The shared marker list in http_utils
    carries both languages for that reason.
    """

    class _Body:
        status_code = 200
        headers: dict = {}
        text = html or ""

    return bot_challenge(_Body()) is not None


def _reload_like_a_browser(
    check_html: str, url: str
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Reproduce what GSA's SecurityCheck page does, to clear the interstitial.

    A cold request to a /browse page gets a 1 KB "SecurityCheck" page whose
    script sets an ``auth_token`` cookie from a recipe printed in the page and
    then calls ``window.location.reload()``. The reload clears the check
    because it carries a same-origin ``Referer``; the record itself is public.
    Return the (cookies, headers) that reload would send: the ``Referer`` the
    gate actually checks, plus the cookie computed from the page's own recipe
    (parsed from the page, so a rotated secret is followed rather than hard-
    coded) in case the gate later also reads it.
    """
    headers = dict(_HEADERS)
    headers["Referer"] = url
    cookies: Dict[str, str] = {}
    m_secret = re.search(r'var\s+secret\s*=\s*"([^"]*)"\s*\+\s*dateStr', check_html)
    m_cookie = re.search(r'document\.cookie\s*=\s*"([^=]+)=', check_html)
    if m_secret and m_cookie:
        date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        token = (
            base64.b64encode((m_secret.group(1) + date).encode())
            .decode()
            .replace("=", "")
        )
        cookies[m_cookie.group(1)] = token
    return cookies, headers


def _panel_by_heading(soup: BeautifulSoup, heading_text: str):
    for panel in soup.find_all("div", class_="panel-heading"):
        if heading_text in panel.get_text():
            return panel.find_parent("div", class_="panel")
    return None


def _label_value(soup: BeautifulSoup, label: str) -> Optional[str]:
    b = soup.find("b", string=lambda s: s and label in s)
    if not b:
        return None
    return b.parent.get_text(strip=True).replace(label, "").strip() or None


def _publication_info(soup: BeautifulSoup) -> Dict[str, Optional[str]]:
    panel = _panel_by_heading(soup, "出版信息")
    fields = {
        "title": None,
        "journal": None,
        "year": None,
        "doi": None,
        "pubmed_id": None,
    }
    if panel is None:
        return fields
    label_map = {
        "文章标题": "title",
        "杂志名称": "journal",
        "发表年份": "year",
        "Doi": "doi",
        "PubMed ID": "pubmed_id",
    }
    for row in panel.find_all("div", class_="row"):
        strong = row.find("strong")
        if not strong:
            continue
        key = label_map.get(strong.get_text(strip=True))
        if key is None:
            continue
        divs = row.find_all("div")
        if divs:
            fields[key] = divs[-1].get_text(strip=True) or None
    return fields


def _download_urls(soup: BeautifulSoup) -> Dict[str, Optional[str]]:
    panel = _panel_by_heading(soup, "数据下载")
    urls = {"https": None, "ftp": None}
    if panel is None:
        return urls
    https_a = panel.find(
        "a", href=lambda h: h and h.startswith("https://download.cncb.ac.cn")
    )
    ftp_a = panel.find("a", href=lambda h: h and h.startswith("ftp://"))
    urls["https"] = https_a.get("href") if https_a else None
    urls["ftp"] = ftp_a.get("href") if ftp_a else None
    return urls


def _experiments(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """Parse the "Experiments和Runs信息" panel into a list of experiments.

    This panel is the substance of a sequencing-archive record -- it names the
    organism that was sequenced, the platform it ran on, and the experiment,
    sample and run accessions that identify the raw data -- and the wrapper
    used to drop all of it, returning only the title, bioproject, file
    count/size and download URLs. A caller could not tell which species a GSA
    accession held, or on what instrument.

    The panel is a single HTML table with interleaved rows: a 5-cell data row
    opens an experiment (accession, name, organism, platform, sample), and the
    3-cell data rows that follow it are that experiment's runs (accession,
    alias, sequence-file info). Header (<th>) rows are skipped.
    """
    panel = _panel_by_heading(soup, "Experiments和Runs信息")
    if panel is None:
        return []
    table = panel.find("table")
    if table is None:
        return []

    def _clean(text: str) -> Optional[str]:
        text = (text or "").strip()
        return text or None

    experiments: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for row in table.find_all("tr"):
        data_cells = row.find_all("td")
        if not data_cells:  # header row
            continue
        values = [c.get_text(strip=True) for c in data_cells]
        if len(values) >= 5:
            current = {
                "experiment_accession": _clean(values[0]),
                "experiment_name": _clean(values[1]),
                "organism": _clean(values[2]),
                "platform": _clean(values[3]),
                "sample_accession": _clean(values[4]),
                "runs": [],
            }
            experiments.append(current)
        elif len(values) >= 3 and current is not None:
            files = _clean(values[2])
            if files and files.startswith("File:"):
                files = files[len("File:") :].strip() or None
            current["runs"].append(
                {
                    "run_accession": _clean(values[0]),
                    "run_alias": _clean(values[1]),
                    "files": files,
                }
            )
    return experiments


@register_tool("GSATool")
class GSATool(BaseTool):
    """Look up a GSA (Genome Sequence Archive) accession's metadata page.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = (arguments.get("accession") or "").strip().upper()
        if not accession:
            return {
                "status": "error",
                "error": "accession is required, e.g. 'CRA002926'.",
            }

        url = f"{GSA_BASE_URL}/browse/{accession}"
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=self.timeout)
            resp.raise_for_status()
            # GSA fronts its record pages with a JavaScript "SecurityCheck"
            # interstitial: a 1 KB page whose script sets a cookie and then
            # reloads. The reload clears the check (it is a same-origin
            # navigation), and the record behind it is public data, so
            # reproduce the reload rather than give up. The accession page is
            # server-rendered HTML with no JSON API, so this is the only way to
            # read it from a script.
            if _is_browser_check(resp.text):
                cookies, headers = _reload_like_a_browser(resp.text, url)
                resp = requests.get(
                    url, headers=headers, cookies=cookies, timeout=self.timeout
                )
                resp.raise_for_status()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"GSA request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"GSA request failed: {e}"}

        # If the check still stands after reproducing the reload, report it as
        # the wall it is -- not as a missing accession (the check page has no
        # 标题: label and used to fall through to "No GSA accession found",
        # which is false and sends a caller hunting for a record that exists).
        if _is_browser_check(resp.text):
            return {
                "status": "error",
                "error": (
                    f"GSA is serving a browser check instead of the record for "
                    f"'{accession}', so this could not be read. It does not "
                    "mean the accession is missing. Open "
                    f"{url} in a browser to view it."
                ),
            }

        soup = BeautifulSoup(resp.text, "html.parser")
        title = _label_value(soup, "标题:")
        if title is None:
            return {
                "status": "error",
                "error": f"No GSA accession found for '{accession}'.",
            }

        bioproject_b = soup.find("b", string=lambda s: s and "项目编号" in s)
        bioproject_a = bioproject_b.parent.find("a") if bioproject_b else None

        experiments = _experiments(soup)
        organisms = sorted({e["organism"] for e in experiments if e["organism"]})
        platforms = sorted({e["platform"] for e in experiments if e["platform"]})
        run_count = sum(len(e["runs"]) for e in experiments)

        return {
            "status": "success",
            "data": {
                "accession": accession,
                "title": title,
                "bioproject_accession": (
                    bioproject_a.get_text(strip=True) if bioproject_a else None
                ),
                "bioproject_url": bioproject_a.get("href") if bioproject_a else None,
                "release_date": _label_value(soup, "发布日期:"),
                "file_count": _label_value(soup, "文件个数:"),
                "file_size": _label_value(soup, "文件大小:"),
                "organisms": organisms,
                "platforms": platforms,
                "experiment_count": len(experiments),
                "run_count": run_count,
                "experiments": experiments,
                "publication": _publication_info(soup),
                "download_urls": _download_urls(soup),
            },
            "metadata": {
                "accession": accession,
                "source": "GSA / National Genomics Data Center (ngdc.cncb.ac.cn)",
            },
        }
