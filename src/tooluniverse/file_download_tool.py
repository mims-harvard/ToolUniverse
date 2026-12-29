"""
File download tool - A curl-like tool for downloading files from URLs.
Supports Windows, Mac, and Linux platforms.
"""

import requests
import os
import shutil
import stat
import tempfile
import time
from contextlib import suppress
from datetime import datetime
from urllib.parse import urlparse
from typing import Dict, Any
from . import public_url
from .base_tool import BaseTool
from .tool_registry import register_tool

# Many sites (Wikipedia, Cloudflare-protected hosts, etc.) reject the default
# python-requests/* User-Agent with 403. Send a generic browser-like UA so the
# tool works on the same set of URLs the user would expect curl to handle.
_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36 ToolUniverse/FileDownload"
    )
}


_FOLDER_PREFIX = "tooluniverse-download-"
_KEPT_SECONDS = 7 * 24 * 3600
_next_cleanup = 0.0  # time.monotonic() of the next look at old folders


def _remove_old_folders() -> None:
    """Remove this user's download folders that nobody has changed for a week.

    Only folders that ``download_file`` made itself, never an ``output_path``. The
    temp folder is listed at most once an hour. Never raises.
    """
    global _next_cleanup
    now = time.monotonic()
    if now < _next_cleanup:
        return
    _next_cleanup = now + 3600
    uid = os.geteuid() if hasattr(os, "geteuid") else None
    with suppress(OSError), os.scandir(tempfile.gettempdir()) as entries:
        for entry in entries:
            if not entry.name.startswith(_FOLDER_PREFIX):
                continue
            with suppress(OSError):  # gone, or not ours to look into
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or uid not in (None, info.st_uid):
                    continue
                changed = [info.st_mtime]
                with os.scandir(entry.path) as files:
                    changed += [f.stat(follow_symlinks=False).st_mtime for f in files]
                if max(changed) + _KEPT_SECONDS < time.time():
                    shutil.rmtree(entry.path, ignore_errors=True)


def _save(response, path: str, chunk_size: int) -> int:
    """Write the body to ``path`` and return its size.

    A download that breaks off leaves no part of the file behind, which somebody
    could take for the whole.
    """
    size = 0
    with open(path, "wb") as f:
        try:
            for chunk in response.iter_content(chunk_size=chunk_size):
                if chunk:
                    f.write(chunk)
                    size += len(chunk)
            return size
        except BaseException:
            f.close()
            if os.path.isfile(path):  # not a device or pipe
                os.remove(os.path.realpath(path))
            raise


@register_tool("FileDownloadTool")
class FileDownloadTool(BaseTool):
    """
    Download files from HTTP/HTTPS URLs - similar to curl.

    Supports:
    - Direct file downloads to specified or temporary locations
    - Binary and text file handling
    - Progress tracking (optional)
    - Cross-platform (Windows, Mac, Linux)

    Expects: {"url": "https://...", "output_path": "/path/to/save"}
    Optional: {"timeout": seconds, "return_content": bool}
    Returns: {"file_path": "...", "file_size": bytes} or {"error": "..."}
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        self.return_key = fields.get("return_key", "file_path")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Download a file from a URL.

        Args:
            arguments: Dictionary containing:
                - url (str): URL to download from
                - output_path (str, optional): Path to save the file
                - timeout (int, optional): Request timeout (default: 30)
                - return_content (bool): Return as text (default: False)
                - chunk_size (int, optional): Chunk size (default: 8192)
                - follow_redirects (bool): Follow redirects (default: True)
        Returns:
            Dict with file_path and file_size, or content, or error
        """
        url = arguments.get("url")
        if not url:
            return {"status": "error", "error": "Parameter 'url' is required."}

        if not (url.startswith("http://") or url.startswith("https://")):
            return {
                "status": "error",
                "error": "URL must start with http:// or https://",
            }

        # Parse parameters
        output_path = arguments.get("output_path")
        timeout = arguments.get("timeout", 30)
        return_content = arguments.get("return_content", False)
        chunk_size = arguments.get("chunk_size", 8192)
        follow_redirects = arguments.get("follow_redirects", True)

        # Determine output path
        if output_path:
            output_path = self._normalize_path(output_path)
            output_dir = os.path.dirname(output_path)
            if output_dir and not os.path.exists(output_dir):
                try:
                    os.makedirs(output_dir, exist_ok=True)
                except Exception as e:
                    return {
                        "status": "error",
                        "error": f"Failed to create directory: {e}",
                    }
        else:
            parsed_url = urlparse(url)
            filename = os.path.basename(parsed_url.path) or "downloaded_file"
            filename = filename.split("?")[0]
            if not filename:
                filename = "downloaded_file"
        try:
            response = public_url.get(
                url,
                timeout=timeout,
                allow_redirects=follow_redirects,
                stream=True,
                headers=_DEFAULT_HEADERS,
            )
            response.raise_for_status()

            if return_content:
                content = response.text
                content_type = response.headers.get("Content-Type", "").lower()
                return {
                    "content": content,
                    "content_type": content_type,
                    "size": len(content),
                    "url": url,
                }

            kept_until = {}
            if not output_path:
                _remove_old_folders()
                # A folder of its own: under a name that anybody can foresee,
                # the file could be somebody else's, or an earlier download.
                folder = tempfile.mkdtemp(prefix=_FOLDER_PREFIX)
                output_path = os.path.join(folder, filename)
                try:
                    file_size = _save(response, output_path, chunk_size)
                except BaseException:
                    os.rmdir(folder)
                    raise
                ends = datetime.fromtimestamp(time.time() + _KEPT_SECONDS)
                kept_until["file_kept_until"] = ends.astimezone().isoformat(
                    timespec="minutes"
                )
            else:
                file_size = _save(response, output_path, chunk_size)

            return {
                "file_path": output_path,
                "file_size": file_size,
                **kept_until,
                "url": url,
                "content_type": response.headers.get("Content-Type", ""),
                "status_code": response.status_code,
            }

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Request timed out after {timeout} seconds",
            }
        except requests.exceptions.HTTPError as e:
            return {"status": "error", "error": f"HTTP error: {e}"}
        except requests.exceptions.ConnectionError as e:
            return {"status": "error", "error": f"Connection error: {e}"}
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": public_url.failure_text("Request failed", e),
            }
        except IOError as e:
            return {"status": "error", "error": f"Failed to write file: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {e}"}

    def _normalize_path(self, path: str) -> str:
        """
        Normalize file path for cross-platform compatibility.

        Args:
            path: File path to normalize

        Returns:
            Normalized path
        """
        path = os.path.expanduser(path)
        path = os.path.expandvars(path)

        if not os.path.isabs(path):
            path = os.path.abspath(path)

        return path


@register_tool("BinaryDownloadTool")
class BinaryDownloadTool(BaseTool):
    """
    Download binary files with chunked streaming.

    Optimized for large binary files like images, videos, executables.
    Supports chunked downloads for better memory management.

    Expects: {"url": "https://...", "output_path": "/path/to/save"}
    Optional: {"chunk_size": bytes, "timeout": seconds}
    Returns: {"file_path": "...", "size": bytes, "content_type": "..."}
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Download binary file from URL.

        Args:
            arguments: Dictionary containing url and optional parameters

        Returns:
            Dictionary with file_path and metadata, or error
        """
        url = arguments.get("url")
        if not url:
            return {"status": "error", "error": "Parameter 'url' is required."}

        output_path = arguments.get("output_path")
        if not output_path:
            msg = "Parameter 'output_path' is required for binary downloads."
            return {"status": "error", "error": msg}

        timeout = arguments.get("timeout", 30)
        # 1MB chunks for binary files
        chunk_size = arguments.get("chunk_size", 1024 * 1024)

        output_path = os.path.expanduser(output_path)
        output_path = os.path.expandvars(output_path)

        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.exists(output_dir):
            try:
                os.makedirs(output_dir, exist_ok=True)
            except Exception as e:
                return {"status": "error", "error": f"Failed to create directory: {e}"}

        try:
            response = public_url.get(
                url, timeout=timeout, stream=True, headers=_DEFAULT_HEADERS
            )
            response.raise_for_status()

            file_size = _save(response, output_path, chunk_size)

            return {
                "file_path": output_path,
                "size": file_size,
                "content_type": response.headers.get("Content-Type", ""),
                "content_length": response.headers.get("Content-Length", ""),
                "url": url,
                "status_code": response.status_code,
            }

        except Exception as e:
            return {
                "status": "error",
                "error": public_url.failure_text("Failed to download binary file", e),
            }


@register_tool("TextDownloadTool")
class TextDownloadTool(BaseTool):
    """
    Download and return text content from URLs.

    Optimized for text files - returns content as string directly.
    Supports encoding detection and normalization.

    Expects: {"url": "https://..."}
    Optional: {"encoding": "utf-8", "timeout": seconds}
    Returns: {"content": "text content", "encoding": "utf-8"}
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Download text content from URL.

        Args:
            arguments: Dictionary containing url and optional parameters

        Returns:
            Dictionary with content and encoding, or error
        """
        url = arguments.get("url")
        if not url:
            return {"status": "error", "error": "Parameter 'url' is required."}

        timeout = arguments.get("timeout", 30)
        encoding = arguments.get("encoding", None)  # Auto-detect if None

        try:
            response = public_url.get(url, timeout=timeout, headers=_DEFAULT_HEADERS)
            response.raise_for_status()

            # ``encoding`` must name the codec the text was actually decoded
            # with. Reporting the server's own guess while a caller-supplied
            # codec did the decoding describes a different decode than the one
            # that happened, and that is precisely the field a reader checks
            # when non-ASCII text comes back corrupted.
            if encoding:
                try:
                    content = response.content.decode(encoding)
                except LookupError:
                    return {
                        "status": "error",
                        "error": f"Unknown text encoding {encoding!r}. The "
                        f"server declared {response.encoding!r}; omit "
                        "'encoding' to use that.",
                    }
                except UnicodeDecodeError as exc:
                    return {
                        "status": "error",
                        "error": f"The body downloaded but is not valid "
                        f"{encoding}: {exc}. The server declared "
                        f"{response.encoding!r}; omit 'encoding' to use that.",
                    }
                encoding_used = encoding
            else:
                content = response.text
                encoding_used = response.encoding

            return {
                "content": content,
                "encoding": encoding_used,
                "encoding_source": "caller" if encoding else "server/auto-detected",
                "declared_encoding": response.encoding,
                "size": len(content),
                "url": url,
                "content_type": response.headers.get("Content-Type", ""),
            }

        except Exception as e:
            return {
                "status": "error",
                "error": public_url.failure_text("Failed to download text content", e),
            }
