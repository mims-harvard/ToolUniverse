# package_tool.py

import requests
import json
from .answer_status import with_success_status
from .base_tool import BaseTool
from typing import Dict, Any
from .tool_registry import register_tool


# A licence field longer than this is the licence text, not its name.
MAX_LICENSE_LENGTH = 200


def _name_from_email(value):
    """The name part of a PyPI contact field such as "Jane Roe <her address>"."""
    if not value:
        return None
    names = [part.split("<")[0].strip(' "\t') for part in value.split(",")]
    return ", ".join(n for n in names if n) or None


def _license(info):
    """The licence of a PyPI release, as its name."""
    expression = info.get("license_expression")
    if expression:
        return expression
    text = (info.get("license") or "").strip()
    if 0 < len(text) <= MAX_LICENSE_LENGTH:
        return text
    classifiers = [
        c.split("::")[-1].strip()
        for c in info.get("classifiers") or []
        if c.startswith("License ::")
    ]
    if classifiers:
        return ", ".join(classifiers)
    if text:
        return (
            f"{text[:MAX_LICENSE_LENGTH]}... (the project declares no licence name, "
            "only this licence text, cut here)"
        )
    return "Not specified"


@register_tool("PackageTool")
class PackageTool(BaseTool):
    """
    Universal tool to provide information about Python packages.
    Fetches real-time data from PyPI API with local fallback.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.package_name = tool_config.get("package_name", "")
        self.local_info = tool_config.get("local_info", {})
        self.pypi_timeout = tool_config.get("pypi_timeout", 5)

    def run(self, arguments):
        """
        Get comprehensive package information.

        Args:
            arguments (dict): Optional parameters for customization

        Returns
            dict: Package information including name, description, installation, docs, usage
        """
        include_examples = arguments.get("include_examples", True)
        source = arguments.get("source", "auto")  # 'auto', 'pypi', 'local'

        try:
            if source == "local":
                return with_success_status(
                    self._get_local_info(include_examples), from_upstream=True
                )
            elif source == "pypi":
                return with_success_status(
                    self._get_pypi_info(include_examples), from_upstream=True
                )
            else:  # auto - try PyPI first, fallback to local
                try:
                    # from_upstream: PyPI's own metadata; failures here raise
                    # or carry status.
                    return with_success_status(
                        self._get_pypi_info(include_examples), from_upstream=True
                    )
                except Exception as e:
                    local = self._get_local_info(include_examples)
                    # The caller could not see why the live data is missing:
                    # the reason went to stdout and the answer looked normal.
                    if isinstance(local, dict):
                        local["pypi_error"] = str(e)
                    return with_success_status(local, from_upstream=True)

        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to get package information: {str(e)}",
                "package_name": self.package_name,
            }

    def _get_pypi_info(self, include_examples: bool = True) -> Dict[str, Any]:
        """Fetch package information from PyPI API"""
        url = f"https://pypi.org/pypi/{self.package_name}/json"

        try:
            response = requests.get(url, timeout=self.pypi_timeout)
            response.raise_for_status()
            pypi_data = response.json()

            info = pypi_data.get("info") or {}
            # PyPI returns project_urls: null (not omitted) for packages that
            # declare no URLs — so .get('project_urls', {}) yields None, and the
            # chained .get() then crashes with "'NoneType' has no attribute 'get'".
            project_urls = info.get("project_urls") or {}

            # Repository URL: PyPI project_urls has no fixed key name -- projects
            # use "Repository", "Source", "Source Code", "Code", "Homepage",
            # or "GitHub" interchangeably (e.g. mne-python only sets "Source
            # Code"). Try the common variants in order before giving up.
            # The keys are free text, so match them case- and space-insensitively
            # ("source code", "Source Code", "SourceCode"), and prefer a code host
            # over the project's home page, which is often only its documentation
            # (numba.pydata.org, openmm.org). The curated repository in local_info
            # is used below when PyPI names none.
            by_name = {
                "".join(k.lower().split()): v for k, v in project_urls.items() if v
            }
            repository = ""
            for key in (
                "repository",
                "source",
                "sourcecode",
                "code",
                "github",
                "gitrepository",
                "development",
                "homepage",
            ):
                if by_name.get(key):
                    repository = by_name[key]
                    break

            # Supported Python versions: `classifiers` is a flat list of ALL PyPI
            # trove classifiers (license, OS, dev status, audience, ...), not
            # just Python versions -- filtering to "Programming Language ::
            # Python :: 3.X" entries gives the real list. Some packages (e.g.
            # mne-python) only declare the generic "Python :: 3" classifier
            # without per-minor-version entries; `requires_python` (e.g.
            # ">=3.10") is the reliable fallback for those.
            classifiers = info.get("classifiers") or []
            python_versions = []
            for classifier in classifiers:
                if not classifier.startswith("Programming Language :: Python ::"):
                    continue
                version = classifier.rsplit("::", 1)[-1].strip()
                if "." in version and version.replace(".", "").isdigit():
                    python_versions.append(version)
            if not python_versions and info.get("requires_python"):
                python_versions = [info["requires_python"]]

            # Last-updated date: `last_serial` is PyPI's internal monotonic
            # change-counter (currently tens of millions), not a timestamp --
            # using it as a Unix epoch decodes to bogus 1970s dates. The real
            # upload date of the current release lives in `urls[*].upload_time_iso_8601`.
            urls_info = pypi_data.get("urls") or []
            last_updated = (
                urls_info[0].get("upload_time_iso_8601", "Unknown")
                if urls_info
                else "Unknown"
            )

            # Build response with PyPI data
            result = {
                "package_name": info.get("name", self.package_name),
                "description": info.get("summary", "No description available"),
                "version": info.get("version", "Unknown"),
                # A project that gives only an author_email, in the modern
                # "Name <address>" form, used to report author "Unknown".
                "author": info.get("author")
                or _name_from_email(info.get("author_email"))
                or info.get("maintainer")
                or _name_from_email(info.get("maintainer_email"))
                or "Unknown",
                # PEP 639 moved the licence to license_expression, and many
                # projects paste their whole licence text into `license`
                # (scipy 55 KB, MDAnalysis 95 KB, matplotlib 75 KB), which this
                # tool returned in full as the "license" of the package.
                "license": _license(info),
                "home_page": info.get("home_page", ""),
                "documentation": project_urls.get("Documentation", ""),
                "repository": repository,
                "python_versions": python_versions,
                "keywords": (
                    info.get("keywords", "").split(",") if info.get("keywords") else []
                ),
                "installation": self._get_installation_instructions(),
                "source": "pypi",
                "last_updated": last_updated,
            }

            # Merge with local enhanced information
            local_info = self.local_info
            if local_info:
                result["category"] = local_info.get("category", "General")
                result["import_name"] = local_info.get("import_name", self.package_name)
                result["popularity"] = local_info.get("popularity", 0)

                # Override with better local descriptions if available
                if local_info.get("description") and len(
                    local_info["description"]
                ) > len(result["description"]):
                    result["description"] = local_info["description"]

                # Add local documentation if PyPI doesn't have it
                if not result["documentation"] and local_info.get("documentation"):
                    result["documentation"] = local_info["documentation"]
                if not result["repository"] and local_info.get("repository"):
                    result["repository"] = local_info["repository"]

            # Add examples if requested
            if include_examples:
                result["usage_example"] = self._get_usage_example()
                result["quick_start"] = self._get_quick_start_guide()

            return result

        except requests.exceptions.RequestException as e:
            raise Exception(f"Failed to fetch from PyPI: {str(e)}")
        except json.JSONDecodeError as e:
            raise Exception(f"Failed to parse PyPI response: {str(e)}")

    def _get_local_info(self, include_examples: bool = True) -> Dict[str, Any]:
        """Get package information from local configuration"""
        if not self.local_info:
            return {
                "status": "error",
                "error": f"No local information available for package '{self.package_name}'",
                "package_name": self.package_name,
            }

        result = {
            "package_name": self.local_info.get("name", self.package_name),
            "description": self.local_info.get(
                "description", "No description available"
            ),
            "version": self.local_info.get("version", "Check PyPI for latest"),
            "category": self.local_info.get("category", "General"),
            "license": self.local_info.get("license", "Not specified"),
            "documentation": self.local_info.get("documentation", ""),
            "repository": self.local_info.get("repository", ""),
            "import_name": self.local_info.get("import_name", self.package_name),
            "python_versions": self.local_info.get("python_versions", ["3.6+"]),
            "dependencies": self.local_info.get("dependencies", []),
            "popularity": self.local_info.get("popularity", 0),
            "keywords": self.local_info.get("keywords", []),
            "installation": self._get_installation_instructions(),
            "source": "local",
        }

        if include_examples:
            result["usage_example"] = self._get_usage_example()
            result["quick_start"] = self._get_quick_start_guide()

        return result

    def _get_installation_instructions(self) -> Dict[str, str]:
        """Generate installation instructions"""
        custom_install = self.local_info.get("installation", {})

        pip = custom_install.get("pip", f"pip install {self.package_name}")
        instructions = {
            "pip": pip,
            # A guessed "conda install <name>" command searches the defaults
            # channel only, where most of these packages do not exist, so it
            # fails for the user. The verified command, with its channel, is in
            # the config; without one, say that there is none.
            "conda": custom_install.get(
                "conda", "# no verified conda command; use the pip command"
            ),
        }
        if pip.startswith("pip install") and "git+" not in pip:
            instructions["pip_upgrade"] = f"pip install --upgrade {self.package_name}"

        # Add additional installation methods if specified
        if "additional" in custom_install:
            instructions.update(custom_install["additional"])

        return instructions

    def _get_usage_example(self) -> str:
        """Get usage example for the package"""
        if self.local_info.get("usage_example"):
            return self.local_info["usage_example"]

        import_name = self.local_info.get("import_name", self.package_name)
        return f"""# Basic usage example for {self.package_name}
import {import_name}

# Add your code here - check the documentation for specific usage
print({import_name}.__version__)"""

    def _get_quick_start_guide(self) -> list:
        """Get quick start guide steps"""
        if self.local_info.get("quick_start"):
            return self.local_info["quick_start"]

        import_name = self.local_info.get("import_name", self.package_name)
        return [
            f"1. Install the package: pip install {self.package_name}",
            f"2. Import in your Python code: import {import_name}",
            "3. Check the documentation for detailed usage examples",
            "4. Start with basic examples and gradually explore advanced features",
        ]
