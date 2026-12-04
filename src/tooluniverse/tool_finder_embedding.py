import json
import gc
import os
import logging
from pathlib import Path
from .utils import get_md5, get_user_cache_dir
from .base_tool import BaseTool
from .tool_registry import register_tool

logger = logging.getLogger(__name__)

# Retrieval instruction used by instruction-tuned encoders (applied to the query only).
_ENCODER_INSTRUCTION = (
    "Instruct: Given a natural-language request from a scientist, retrieve the software "
    "tool that can fulfill it\nQuery: "
)

# Built-in alternative encoders selectable at call time via the ``embedding_model`` argument.
# Each maps to the ``configs`` used to build a ToolFinderEmbedding with that encoder. This lets a
# single embedding Tool Finder switch encoders on demand instead of registering a separate tool
# per encoder. "default" (or an unset argument) uses the tool's configured model (e.g. ToolRAG-T1).
#: Opt-in for letting a per-call ``embedding_model`` choice download its encoder. An agent
#: picks that argument from the tool schema, and the open encoders are 7B models (the
#: gte-Qwen2-7B-instruct weights are about 28 GB): downloading them inside a tool call
#: filled a user's home quota mid-run. Without the opt-in, a per-call encoder loads only
#: from the local model cache.
ENCODER_DOWNLOAD_ENV = "TOOLUNIVERSE_ALLOW_ENCODER_DOWNLOAD"

KNOWN_ENCODERS = {
    "gte-qwen2-7b": {
        "tool_finder_model": "Alibaba-NLP/gte-Qwen2-7B-instruct",
        "trust_remote_code": True,
        "query_prompt": _ENCODER_INSTRUCTION,
    },
    "e5-mistral-7b": {
        "tool_finder_model": "intfloat/e5-mistral-7b-instruct",
        "trust_remote_code": True,
        "query_prompt": _ENCODER_INSTRUCTION,
    },
    "openai-3-large": {
        "tool_finder_model": "text-embedding-3-large",
        "embedding_backend": "openai",
    },
    "openai-3-small": {
        "tool_finder_model": "text-embedding-3-small",
        "embedding_backend": "openai",
    },
}


@register_tool("ToolFinderEmbedding")
class ToolFinderEmbedding(BaseTool):
    """
    A tool finder model that uses RAG (Retrieval-Augmented Generation) to find relevant tools
    based on user queries using semantic similarity search.

    This class leverages sentence transformers to encode tool descriptions and find the most
    relevant tools for a given query through embedding-based similarity matching.

    Attributes:
        rag_model_name (str): Name of the sentence transformer model for embeddings
        rag_model (SentenceTransformer): The loaded sentence transformer model
        tool_desc_embedding (torch.Tensor): Cached embeddings of tool descriptions
        tool_name (list): List of available tool names
        tool_embedding_path (str): Path to cached tool embeddings file
        special_tools_name (list): List of special tools to exclude from results
        tooluniverse: Reference to the tool universe containing all tools
    """

    def __init__(self, tool_config, tooluniverse):
        """
        Initialize the ToolFinderEmbedding with configuration and RAG model.

        Args:
            tool_config (dict): Configuration dictionary for the tool
        """
        super().__init__(tool_config)
        self.rag_model = None
        self.tool_desc_embedding = None
        self.tool_name = None
        self.tool_embedding_path = None
        _configs = tool_config.get("configs", {})
        toolfinder_model = _configs.get("tool_finder_model")
        self.toolfinder_model = toolfinder_model

        # Embedding backend selection. Default is UNCHANGED: a local SentenceTransformer model
        # (``tool_finder_model``, e.g. ToolRAG-T1). Set ``embedding_backend: "openai"`` (or
        # "azure") to embed with a hosted model via ToolUniverse's shared embedding stack
        # (``tooluniverse.database_setup``). In that case ``tool_finder_model`` is the hosted
        # model name (a single model, not two), e.g.:
        #     {"tool_finder_model": "text-embedding-3-large", "embedding_backend": "openai"}
        # The legacy key ``openai_embedding_model`` is still accepted. Provider (azure vs openai)
        # and credentials are resolved by ``provider_resolver``; with no hosted credentials the
        # tool falls back to the local model.
        _backend = str(_configs.get("embedding_backend", "local")).lower()
        _legacy = _configs.get("openai_embedding_model") or _configs.get(
            "embedding_model_openai"
        )
        if _legacy:
            self.openai_embedding_model, _want_hosted = _legacy, True
        elif _backend in ("openai", "azure", "hosted"):
            self.openai_embedding_model, _want_hosted = toolfinder_model, True
        else:
            self.openai_embedding_model, _want_hosted = None, False
        # Optional per-encoder instruction prompts (default empty = original behavior).
        # Instruction-tuned retrievers (e.g. gte-Qwen2, E5-mistral) expect a short task
        # instruction on the query; some also prefix documents.
        self.query_prompt = _configs.get("query_prompt", "")
        self.document_prompt = _configs.get("document_prompt", "")
        # Some encoders ship their architecture as repo code and require trust_remote_code.
        # Default False keeps the deployed ToolRAG-T1 behavior byte-identical.
        self.trust_remote_code = bool(_configs.get("trust_remote_code", False))
        # Load the encoder from the local model cache only (never download). Set for encoders
        # chosen per call (see ``_resolve_finder``); default False leaves ToolRAG-T1 unchanged.
        self.local_files_only = bool(_configs.get("local_files_only", False))
        self._embed_provider = None
        self._embedder = None
        if _want_hosted:
            try:
                from .database_setup.provider_resolver import resolve_provider

                prov = resolve_provider(
                    None
                )  # azure > openai > huggingface > local, by creds
                if prov in ("azure", "openai"):
                    self._embed_provider = prov
            except Exception as e:  # noqa: BLE001
                logger.warning("Could not resolve hosted embedding provider: %s", e)
        self.use_openai_embedding = self._embed_provider is not None
        if _want_hosted and not self.use_openai_embedding:
            logger.warning(
                "Hosted embedding requested (model=%s) but no Azure/OpenAI credentials found; "
                "falling back to local model.",
                self.openai_embedding_model,
            )
        # Get exclude tools from config, with fallback to default list
        self.exclude_tools = tool_config.get(
            "exclude_tools",
            tool_config.get("configs", {}).get(
                "exclude_tools", ["Tool_RAG", "Tool_Finder", "Finish", "CallAgent"]
            ),
        )
        self._dependencies_available = False
        self._dependency_error = None
        # Cache of alternative-encoder finders built on demand (see _resolve_finder).
        self._sub_finders = {}

        try:
            self.load_rag_model()
            logger.info(
                f"Using toolfinder model: {toolfinder_model}, GPU is required for this model for fast speed..."
            )
            # Initialize embeddings with currently available tools
            # Note: Embeddings will be refreshed automatically when run() is called if tools are loaded later
            self.load_tool_desc_embedding(
                tooluniverse, exclude_names=self.exclude_tools
            )
            if self.tool_name is None or len(self.tool_name) == 0:
                logger.warning(
                    "Tool_RAG initialized with no tools. Embeddings will be generated when tools are loaded."
                )
            self._dependencies_available = True
        except ImportError as e:
            self._dependency_error = e
            # Don't raise - allow tool to be created but mark as unavailable
            import warnings

            warnings.warn(
                "ToolFinderEmbedding initialized without dependencies. "
                "Install missing packages with: pip install tooluniverse[embedding] "
                "or pip install tooluniverse[ml]",
                UserWarning,
                stacklevel=2,
            )

    def _maybe_refresh_embeddings(self):
        """
        Check if the tool list has changed and refresh embeddings if needed.

        This method is called before each Tool_RAG query to ensure the embeddings
        are up-to-date with the currently loaded tools. This is critical when using
        Tool_RAG via HTTP API where tools are loaded dynamically.
        """
        if not hasattr(self, "tooluniverse") or self.tooluniverse is None:
            logger.warning("ToolUniverse not initialized, skipping embedding refresh")
            return

        # AUTO-LOAD: If tools not fully loaded, load them now
        # Check if tools are not loaded or only partially loaded (< 100 tools means incomplete)
        if len(self.tooluniverse.all_tools) < 100:
            logger.info(
                f"Tool_Finder (embedding): Only {len(self.tooluniverse.all_tools)} tools loaded, loading all tools now..."
            )
            # Force full load by clearing filters and loading everything
            self.tooluniverse.load_tools(include_tools=None, tool_type=None)

        # Get current tool names (excluding special tools)
        current_tool_names = [
            tool["name"]
            for tool in self.tooluniverse.all_tools
            if tool["name"] not in self.exclude_tools
        ]

        # Check if tool list has changed
        needs_refresh = False

        if self.tool_name is None or len(self.tool_name) == 0:
            # No embeddings loaded yet
            needs_refresh = True
            reason = "No embeddings loaded"
        elif set(current_tool_names) != set(self.tool_name):
            # Tool list has changed
            needs_refresh = True
            reason = f"Tool list changed ({len(self.tool_name)} → {len(current_tool_names)} tools)"

        if needs_refresh:
            logger.info(f"Refreshing Tool_RAG embeddings... ({reason})")
            self.load_tool_desc_embedding(
                self.tooluniverse, exclude_names=self.exclude_tools
            )
            logger.info(
                f"Tool_RAG embeddings refreshed: {len(self.tool_name)} tools indexed"
            )

    def load_rag_model(self):
        """
        Load the sentence transformer model for RAG-based tool retrieval.

        Configures the model with appropriate sequence length and tokenizer settings
        for optimal performance in tool description encoding.

        The model is automatically moved to GPU if available for faster inference.

        Raises:
            ImportError: If sentence-transformers is not installed.
        """
        # Hosted embedding backend: use the shared Embedder; no local SentenceTransformer needed.
        if self.use_openai_embedding:
            from .database_setup.embedder import Embedder
            from .database_setup.provider_resolver import resolve_model

            model_id = resolve_model(self._embed_provider, self.openai_embedding_model)
            self.openai_embedding_model = model_id
            self._embedder = Embedder(
                provider=self._embed_provider,
                model=model_id,
                batch_size=100,
                max_retries=5,
            )
            self.rag_model = None
            logger.info(
                "ToolFinderEmbedding using hosted embedding backend (%s): %s",
                self._embed_provider,
                model_id,
            )
            return

        try:
            from sentence_transformers import SentenceTransformer
            import torch
        except ImportError as e:
            raise ImportError(
                "ToolFinderEmbedding requires 'sentence-transformers' package. "
                "Install it with: pip install tooluniverse[embedding] or pip install tooluniverse[ml]"
            ) from e

        # Determine device: use GPU if available, otherwise CPU
        if torch.cuda.is_available():
            device = "cuda"
            logger.info(f"CUDA is available. GPU count: {torch.cuda.device_count()}")
            logger.info(f"Current CUDA device: {torch.cuda.current_device()}")
            logger.info(f"GPU name: {torch.cuda.get_device_name(0)}")
        else:
            device = "cpu"
            logger.warning("CUDA is not available. Using CPU.")

        # Load model on the appropriate device. trust_remote_code (default False, so the
        # deployed ToolRAG-T1 behavior is unchanged) is required by some encoders whose custom
        # architecture ships as repo code (e.g. gte-large-en-v1.5, gte-Qwen2-*'s bidirectional
        # variant); set the config ``trust_remote_code: true`` to use those as the encoder.
        logger.info(f"Loading SentenceTransformer model on device: {device}")
        options = {"local_files_only": True} if self.local_files_only else {}
        self.rag_model = SentenceTransformer(
            self.toolfinder_model,
            device=device,
            trust_remote_code=self.trust_remote_code,
            **options,
        )
        self.rag_model.max_seq_length = 4096
        self.rag_model.tokenizer.padding_side = "right"

        # Verify model is on correct device
        logger.info(f"Model device after loading: {self.rag_model.device}")

        # Log device information
        if torch.cuda.is_available():
            logger.info(
                f"Tool_RAG model loaded on GPU: {torch.cuda.get_device_name(0)}"
            )
        else:
            logger.warning("Tool_RAG model loaded on CPU (GPU not available)")

    # ------------------------------------------------------------------ hosted embedding backend
    def _embed_model_id(self):
        """Short id used in the on-disk embedding cache filename (backend-aware)."""
        name = (
            self.openai_embedding_model
            if self.use_openai_embedding
            else self.toolfinder_model
        )
        return str(name).split("/")[-1]

    def _embed_texts(self, texts, prompt=""):
        """Encode texts with the active backend. The local path defaults to the original
        behavior (empty prompt); ``prompt`` lets instruction-tuned encoders receive their
        recommended query/document instruction (configs ``query_prompt``/``document_prompt``).
        The hosted path delegates to ToolUniverse's shared ``Embedder`` (batching,
        retry/backoff, Azure's one-string-at-a-time handling) and returns an L2-normalized
        CPU tensor; any prompt is prepended to each text since hosted APIs take no prompt arg."""
        if self.use_openai_embedding:
            import numpy as np
            import torch

            inputs = [prompt + t for t in texts] if prompt else texts
            vecs = self._embedder.embed(inputs).astype("float32")
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12
            return torch.from_numpy(vecs)
        return self.rag_model.encode(
            texts, prompt=prompt, normalize_embeddings=True, convert_to_tensor=True
        )

    def _similarity(self, query_embeddings, doc_embeddings):
        """Cosine similarity. The local backend uses the SentenceTransformer helper (unchanged
        behavior); the hosted backend uses a normalized dot product."""
        if not self.use_openai_embedding:
            return self.rag_model.similarity(query_embeddings, doc_embeddings)
        return query_embeddings @ doc_embeddings.T

    def load_tool_desc_embedding(
        self,
        tooluniverse,
        include_names=None,
        exclude_names=None,
        include_categories=None,
        exclude_categories=None,
    ):
        """
        Load or generate embeddings for tool descriptions from the tool universe.

        This method either loads cached embeddings from disk or generates new ones by encoding
        all tool descriptions. Embeddings are cached to disk for faster subsequent loads.
        Memory is properly cleaned up after embedding generation to avoid OOM issues.

        Args:
            tooluniverse: ToolUniverse instance containing all available tools
            include_names (list, optional): Specific tool names to include
            exclude_names (list, optional): Tool names to exclude
            include_categories (list, optional): Tool categories to include
            exclude_categories (list, optional): Tool categories to exclude
        """
        self.tooluniverse = tooluniverse
        logger.info("Loading tool descriptions and embeddings...")
        self.tool_name, _ = tooluniverse.refresh_tool_name_desc(
            enable_full_desc=True,
            include_names=include_names,
            exclude_names=exclude_names,
            include_categories=include_categories,
            exclude_categories=exclude_categories,
        )

        # Get filtered tools that match the tool_name list
        filtered_tools = []
        tool_name_set = set(self.tool_name)
        for tool in tooluniverse.all_tools:
            if tool["name"] in tool_name_set:
                filtered_tools.append(tool)

        all_tools_str = [
            json.dumps(each)
            for each in tooluniverse.prepare_tool_prompts(filtered_tools)
        ]
        # The cache key must include every setting that changes the DOCUMENT embeddings, not
        # just the tool text: the backend, whether remote code is trusted (which can select a
        # different model class for the same name), and any document prompt. Omitting these
        # silently reuses mismatched vectors when the same model name is reloaded with different
        # settings (e.g. gte-Qwen2 loaded with vs. without trust_remote_code).
        cache_key = (
            str(all_tools_str)
            + f"|backend={self._embed_provider or 'local'}"
            + f"|trc={self.trust_remote_code}|docprompt={self.document_prompt}"
        )
        md5_value = get_md5(cache_key)
        logger.debug(f"MD5 hash of tools+config: {md5_value}")

        # Use ToolUniverse cache directory for embeddings
        cache_dir = Path(get_user_cache_dir()) / "embeddings"
        cache_dir.mkdir(parents=True, exist_ok=True)
        embedding_filename = (
            self._embed_model_id() + "tool_embedding_" + md5_value + ".pt"
        )
        self.tool_embedding_path = str(cache_dir / embedding_filename)

        try:
            import torch
        except ImportError:
            raise ImportError(
                "ToolFinderEmbedding requires 'torch' package. "
                "Install it with: pip install tooluniverse[embedding] or pip install tooluniverse[ml]"
            ) from None

        # Determine target device for loading embeddings
        if self.use_openai_embedding:
            target_device = (
                "cpu"  # hosted backend has no GPU model; keep vectors on CPU
            )
        elif hasattr(self.rag_model, "device"):
            target_device = self.rag_model.device
        else:
            target_device = "cuda" if torch.cuda.is_available() else "cpu"

        logger.info(f"Loading embeddings to device: {target_device}")

        try:
            # Load embeddings directly to the target device (GPU if available)
            # This is more efficient than loading to CPU then moving to GPU
            self.tool_desc_embedding = torch.load(
                self.tool_embedding_path, map_location=target_device, weights_only=False
            )

            # Ensure it is a tensor
            if not isinstance(self.tool_desc_embedding, torch.Tensor):
                self.tool_desc_embedding = torch.tensor(
                    self.tool_desc_embedding, device=target_device
                )

            # PyTorch meta tensor fix: handle meta tensors if present
            if self.tool_desc_embedding.device.type == "meta":
                logger.info("Detected meta tensor, using to_empty()")
                self.tool_desc_embedding = self.tool_desc_embedding.to_empty(
                    device=target_device
                )
            elif self.tool_desc_embedding.device != target_device:
                # Move to target device if not already there
                logger.info(
                    f"Moving embeddings from {self.tool_desc_embedding.device} to {target_device}"
                )
                self.tool_desc_embedding = self.tool_desc_embedding.to(target_device)

            logger.info(
                f"Embeddings loaded on device: {self.tool_desc_embedding.device}"
            )

            assert len(self.tool_desc_embedding) == len(self.tool_name), (
                "The number of tools in the tool_name list is not equal to the number of tool_desc_embedding."
            )
            logger.info("Successfully loaded cached embeddings")
        except (RuntimeError, AssertionError, OSError):
            self.tool_desc_embedding = None
            logger.info("Inferring tool description embeddings...")

            # Generate embeddings (local SentenceTransformer or hosted OpenAI/Azure backend)
            self.tool_desc_embedding = self._embed_texts(
                all_tools_str, prompt=self.document_prompt
            )

            # Save embeddings to disk
            torch.save(self.tool_desc_embedding, self.tool_embedding_path)
            logger.info("Finished inferring and saving tool description embeddings")

            # Clean up intermediate variables
            del all_tools_str

            # Force GPU memory cleanup
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.synchronize()

            # Force CPU memory cleanup
            gc.collect()

            logger.debug("Memory cleanup completed. Embeddings are ready for use")

    def rag_infer(self, query, top_k=5):
        """
        Perform RAG inference to find the most relevant tools for a given query.

        Uses semantic similarity between the query embedding and pre-computed tool embeddings
        to identify the most relevant tools.

        Args:
            query (str): User query or description of desired functionality
            top_k (int, optional): Number of top tools to return. Defaults to 5.

        Returns
            list: List of top-k tool names ranked by relevance to the query

        Raises:
            ImportError: If dependencies are not available.
            SystemExit: If tool_desc_embedding is not loaded
        """
        if not self._dependencies_available:
            raise ImportError(
                "ToolFinderEmbedding requires dependencies. "
                "Install with: pip install tooluniverse[embedding] or "
                "pip install tooluniverse[ml]"
            ) from self._dependency_error

        # Lazy import torch (should already be imported, but for safety)
        try:
            import torch
        except ImportError:
            raise ImportError(
                "ToolFinderEmbedding requires 'torch' package. "
                "Install it with: pip install tooluniverse[embedding] or pip install tooluniverse[ml]"
            ) from None

        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        # Check if embeddings are available
        if self.tool_desc_embedding is None or (
            hasattr(self.tool_desc_embedding, "shape")
            and self.tool_desc_embedding.shape[0] == 0
        ):
            raise RuntimeError(
                "Tool_RAG has no indexed tools. "
                "This typically happens when Tool_RAG is called before other tools are loaded. "
                "Please load tools first using load_tools() before calling Tool_RAG."
            )

        queries = [query]
        query_embeddings = self._embed_texts(queries, prompt=self.query_prompt)

        # Ensure both embeddings are on the same device before similarity calculation
        # Query embeddings are created on the model's device (GPU if available)
        # But tool embeddings might be on a different device (e.g., moved from CPU cache)
        # This prevents tensor device mismatch errors during similarity computation
        if isinstance(query_embeddings, torch.Tensor) and isinstance(
            self.tool_desc_embedding, torch.Tensor
        ):
            if query_embeddings.device != self.tool_desc_embedding.device:
                # PyTorch meta tensor fix: use to_empty() for meta tensors, to() for regular tensors
                target_device = query_embeddings.device
                if self.tool_desc_embedding.device.type == "meta":
                    # New PyTorch: meta tensors require to_empty()
                    self.tool_desc_embedding = self.tool_desc_embedding.to_empty(
                        device=target_device
                    )
                else:
                    # Old PyTorch or regular tensors: use standard to()
                    self.tool_desc_embedding = self.tool_desc_embedding.to(
                        target_device
                    )

        scores = self._similarity(query_embeddings, self.tool_desc_embedding)
        top_k = min(top_k, len(self.tool_name))
        top_k_indices = torch.topk(scores, top_k).indices.tolist()[0]
        top_k_tool_names = [self.tool_name[i] for i in top_k_indices]
        return top_k_tool_names

    def find_tools(
        self,
        message=None,
        picked_tool_names=None,
        rag_num=5,
        return_call_result=False,
        categories=None,
    ):
        """
        Find relevant tools based on a message or pre-selected tool names.

        This method either uses RAG inference to find tools based on a message or processes
        a list of pre-selected tool names. It filters out special tools and returns tool
        prompts suitable for use in agent workflows.

        Args:
            message (str, optional): Query message to find tools for. Required if picked_tool_names is None.
            picked_tool_names (list, optional): Pre-selected tool names to process. Required if message is None.
            rag_num (int, optional): Number of tools to return after filtering. Defaults to 5.
            return_call_result (bool, optional): If True, returns both prompts and tool names. Defaults to False.
            categories (list, optional): List of tool categories to filter by. Currently not implemented for embedding-based search.

        Returns
            str or tuple:

                - If return_call_result is False: Tool prompts as a formatted string
                - If return_call_result is True: Tuple of (tool_prompts, tool_names)

        Raises:
            AssertionError: If both message and picked_tool_names are None
        """
        extra_factor = 1.5  # Factor to retrieve more than rag_num
        if picked_tool_names is None:
            assert picked_tool_names is not None or message is not None
            picked_tool_names = self.rag_infer(
                message, top_k=int(rag_num * extra_factor)
            )

        picked_tool_names_no_special = []
        for tool in picked_tool_names:
            if tool not in self.exclude_tools:
                picked_tool_names_no_special.append(tool)
        picked_tool_names_no_special = picked_tool_names_no_special[:rag_num]
        picked_tool_names = picked_tool_names_no_special[:rag_num]

        picked_tools = self.tooluniverse.get_tool_specification_by_names(
            picked_tool_names
        )
        picked_tools_prompt = self.tooluniverse.prepare_tool_prompts(picked_tools)
        if return_call_result:
            return picked_tools_prompt, picked_tool_names
        return picked_tools_prompt

    def _resolve_finder(self, embedding_model):
        """Return the finder to use for a request. Default (unset/"default") is this instance.
        Otherwise pick a built-in alternative encoder (KNOWN_ENCODERS) and build/cache a finder
        for it on demand, so one embedding Tool Finder can switch encoders per call rather than
        exposing a separate registered tool per encoder."""
        if not embedding_model or embedding_model in ("default", self.toolfinder_model):
            return self
        spec = KNOWN_ENCODERS.get(embedding_model)
        if spec is None:
            logger.warning(
                "Unknown embedding_model %r; using the default encoder. Available options: %s",
                embedding_model,
                ["default", *KNOWN_ENCODERS],
            )
            return self
        if embedding_model not in self._sub_finders:
            # Hosted encoders are not downloaded; only local open encoders are cache-bound.
            cache_only = "embedding_backend" not in spec and os.environ.get(
                ENCODER_DOWNLOAD_ENV, ""
            ).strip().lower() not in ("1", "true", "yes")
            configs = {**spec, "exclude_tools": self.exclude_tools}
            if cache_only:
                configs["local_files_only"] = True
            sub_config = {
                "name": self.tool_config.get("name", self.__class__.__name__),
                "type": "ToolFinderEmbedding",
                "configs": configs,
            }
            try:
                finder = ToolFinderEmbedding(sub_config, self.tooluniverse)
            except Exception as exc:
                if not cache_only:
                    raise
                raise RuntimeError(
                    f"Encoder {embedding_model!r} ({spec['tool_finder_model']}) is not in the local "
                    f"model cache, and a tool call does not download it. Use embedding_model="
                    f"'default', download the model beforehand, or set {ENCODER_DOWNLOAD_ENV}=1."
                ) from exc
            self._sub_finders[embedding_model] = finder
        return self._sub_finders[embedding_model]

    def run(self, arguments):
        """
        Run the tool finder with given arguments following the standard tool interface.

        This is the main entry point for using ToolFinderEmbedding as a standard tool.
        It extracts parameters from the arguments dictionary and delegates to find_tools().

        Args:
            arguments (dict): Dictionary containing:

                - description (str, optional): Query message to find tools for (maps to 'message')
                - limit (int, optional): Number of tools to return (maps to 'rag_num'). Defaults to 5.
                - picked_tool_names (list, optional): Pre-selected tool names to process
                - return_call_result (bool, optional): Whether to return both prompts and names. Defaults to False.
                - categories (list, optional): List of tool categories to filter by
                - embedding_model (str, optional): Select the embedding encoder for this search
                  ('default', 'gte-qwen2-7b', 'e5-mistral-7b', 'openai-3-large', 'openai-3-small').
        """
        import copy

        arguments = copy.deepcopy(arguments)

        # Optionally switch to an alternative encoder for this request.
        finder = self._resolve_finder(arguments.get("embedding_model"))

        # Refresh embeddings if tool list has changed
        # This ensures Tool_RAG works correctly when tools are loaded after initialization
        finder._maybe_refresh_embeddings()

        # Extract parameters from arguments with defaults
        message = arguments.get("description", None)
        rag_num = arguments.get("limit", 5)
        picked_tool_names = arguments.get("picked_tool_names", None)
        return_call_result = arguments.get("return_call_result", False)
        categories = arguments.get("categories", None)

        # Call the existing find_tools method on the selected finder
        return finder.find_tools(
            message=message,
            picked_tool_names=picked_tool_names,
            rag_num=rag_num,
            return_call_result=return_call_result,
            categories=categories,
        )
