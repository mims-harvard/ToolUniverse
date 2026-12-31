"""Heavy libraries load in the call that needs them, not with the tool module."""

import hashlib
import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit


def _loaded(code, libraries, **env):
    """Run `code` in a fresh process; return which of `libraries` it loaded."""
    code += (
        "\nimport json, sys\n"
        f"print(json.dumps([m for m in {libraries!r} if m in sys.modules]))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": "true", **env},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(
    "module, libraries",
    [
        ("euhealth.euhealth_tool", ("faiss", "numpy", "huggingface_hub")),
        (
            "database_setup.embedding_database",
            ("faiss", "numpy", "huggingface_hub"),
        ),
        ("database_setup.embedding_sync", ("faiss", "numpy", "huggingface_hub")),
        ("web_search_tool", ("mcp",)),
        ("nhanes_tool", ("pandas",)),
        ("clinical_society_tools", ("pdfplumber",)),
    ],
)
def test_the_module_loads_without_them(module, libraries):
    assert _loaded(f"import tooluniverse.{module}", libraries) == []


@pytest.mark.parametrize(
    "call, message",
    [
        ("AzureOpenAIClient('gpt-4o', None, log)", "AZURE_OPENAI_API_KEY not set"),
        ("GeminiClient('gemini-2.5-flash', log)", "GEMINI_API_KEY not found"),
        ("OpenAICompatibleClient('gpt-4o', log)", "OPENAI_API_KEY not set"),
        ("OpenRouterClient('openai/gpt-5', log)", "OPENROUTER_API_KEY not set"),
        (
            "AtlasCloudClient('deepseek-ai/deepseek-v4.1-flash', log)",
            "ATLASCLOUD_API_KEY not set",
        ),
    ],
)
def test_a_missing_key_is_reported_before_the_client_library_loads(call, message):
    code = f"""
import logging
from tooluniverse import llm_clients
llm_clients.get_credential = lambda name: None
log = logging.getLogger("test")
try:
    llm_clients.{call}
except ValueError as error:
    assert str(error) == {message!r}, error
else:
    raise SystemExit("no error for a missing key")
"""
    assert _loaded(code, ("openai", "google.genai")) == []


def test_a_keyword_search_does_not_load_faiss(tmp_path):
    code = f"""
from tooluniverse.database_setup.search import SearchEngine
from tooluniverse.database_setup.sqlite_store import SQLiteStore
path = {str(tmp_path / "c.db")!r}
store = SQLiteStore(path)
store.upsert_collection("c", description="", embedding_model="m", embedding_dimensions=32)
store.insert_docs("c", [("1", "cancer survival data", {{}}, "h1")])
hits = SearchEngine(db_path=path).keyword_search("c", "cancer")
assert [hit["text"] for hit in hits] == ["cancer survival data"], hits
"""
    env = {"TOOLUNIVERSE_TMPDIR": str(tmp_path)}
    assert _loaded(code, ("faiss", "numpy"), **env) == []


def test_every_search_method_works_with_stand_in_embeddings(tmp_path, monkeypatch):
    """The tests with a real embedding provider are skipped without its key."""
    import numpy as np

    from tooluniverse.database_setup import pipeline
    from tooluniverse.database_setup.embedder import Embedder

    def embed(self, texts):
        rows = [[b / 255 for b in hashlib.sha256(t.encode()).digest()] for t in texts]
        return np.array(rows, dtype="float32")

    def init(self, provider, model, batch_size=100, max_retries=5):
        self.provider, self.model = provider, model

    monkeypatch.setattr(Embedder, "__init__", init)
    monkeypatch.setattr(Embedder, "embed", embed)
    monkeypatch.setattr(pipeline, "get_model_dim", lambda *a, **k: 32)
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path))
    monkeypatch.setenv("EMBED_PROVIDER", "local")
    monkeypatch.setenv("EMBED_MODEL", "m")

    texts = ["heart disease registry", "cancer survival data", "air quality Spain"]
    docs = [(str(i), text, {"i": i}, f"h{i}") for i, text in enumerate(texts)]
    db_path = str(tmp_path / "stand_in.db")
    pipeline.build_collection(db_path, "stand_in", docs, "local", "m")

    for method in ("keyword", "embedding", "hybrid"):
        hits = pipeline.search(
            db_path, "stand_in", "cancer survival data", method=method, top_k=1
        )
        assert [hit["text"] for hit in hits] == ["cancer survival data"], method
