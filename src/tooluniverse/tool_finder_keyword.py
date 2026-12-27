"""
Keyword-based Tool Finder - An advanced keyword search tool for finding relevant tools.

This tool provides sophisticated keyword matching functionality using natural language
processing techniques including tokenization, stop word removal, stemming, and TF-IDF
scoring for improved relevance ranking. It serves as a robust search method when
AI-powered search methods are unavailable.
"""

import json
import re
import threading
import math
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cached_property
from itertools import accumulate
from typing import Dict, Iterable, Iterator, List, Optional
from ._term_postings import TermPostings
from .base_tool import BaseTool
from .tool_record import peek
from .tool_registry import register_tool

# A whole run of word characters. ``_Stems`` drops those that are no index words, once
# per distinct word, which is cheaper than a pattern that rejects each occurrence.
_WORD = re.compile(r"\w+")
_INDEX_WORD = re.compile(r"[a-z][a-z0-9]*")
_HYPHENATED = re.compile(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b")


class _Stems(dict):
    """Lowercased word -> its stem, worked out on first use; "" if it is not indexed."""

    def __init__(self, finder: "ToolFinderKeyword") -> None:
        self._finder = finder

    def __missing__(self, word: str) -> str:
        finder = self._finder
        stem = ""
        if _INDEX_WORD.fullmatch(word) and word not in finder.STOP_WORDS:
            stem = finder._apply_stemming(word)
            if len(stem) < 2:  # two letters are enough for acronyms like IL, CD
                stem = ""
        self[word] = stem
        return stem


class _JoinedTexts:
    """Many short texts as one, so that one substring search covers all of them."""

    def __init__(self, texts: Iterable[str]) -> None:
        # Bytes, because one character beyond Latin-1 doubles the size of a str.
        encoded = [text.encode("utf-8", "surrogatepass") for text in texts]
        self._joined = b"\n".join(encoded)
        self._starts = array("I", accumulate((len(t) + 1 for t in encoded), initial=0))

    def containing(self, part: str) -> Iterator[int]:
        """Number of each text that holds ``part``, which must not be empty.

        A ``part`` with a line break can also be found across two texts.
        """
        wanted = part.encode("utf-8", "surrogatepass")
        at = self._joined.find(wanted)
        while at >= 0:
            number = bisect_right(self._starts, at) - 1
            yield number
            at = self._joined.find(wanted, self._starts[number + 1])


class _ToolIndex(dict):
    """Tool name -> its index entry, and what a search needs of all entries at once.

    That is kept here, so every finder that shares the index shares it too.
    """

    def prepare(self) -> None:
        """Work out now what depends only on the names and descriptions.

        Not ``lengths``: whoever extends the finder can still set the word counts of
        the entries after the build, and any first search works them out.
        """
        self.names
        self.joined_names  # makes name_forms too
        self.joined_descriptions

    @cached_property
    def names(self) -> List[str]:
        return list(self)

    @cached_property
    def name_forms(self) -> List[str]:
        """Names as the exact-match bonus compares them, spaces as underscores."""
        return [name.lower().replace(" ", "_") for name in self]

    @cached_property
    def joined_names(self) -> _JoinedTexts:
        return _JoinedTexts(self.name_forms)

    @cached_property
    def joined_descriptions(self) -> _JoinedTexts:
        return _JoinedTexts(
            (entry["tool"].get("description") or "").lower() for entry in self.values()
        )

    @cached_property
    def lengths(self) -> Dict[str, float]:
        """Words per tool, the document length in BM25."""
        return {
            name: max(entry.get("raw_token_count", entry["total_terms"]), 1)
            for name, entry in self.items()
        }


@register_tool("ToolFinderKeyword")
class ToolFinderKeyword(BaseTool):
    """
    Advanced keyword-based tool finder that uses sophisticated text processing and TF-IDF scoring.

    This class implements natural language processing techniques for tool discovery including:
    - Tokenization and normalization
    - Stop word removal
    - Basic stemming
    - TF-IDF relevance scoring
    - Semantic phrase matching

    The search operates by parsing user queries to extract key terms, processing them through
    NLP pipelines, and matching against pre-built indices of tool metadata for efficient
    and relevant tool discovery.
    """

    # Common English stop words to filter out.
    # NOTE: domain-meaningful terms like "search", "find", "query" are intentionally
    # excluded from this list so that queries like "UniProt search" keep the
    # discriminating token "search" and can match UniProt_search over unrelated tools.
    STOP_WORDS = {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "he",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "that",
        "to",
        "was",
        "will",
        "with",
        "the",
        "this",
        "but",
        "they",
        "have",
        "had",
        "what",
        "said",
        "each",
        "which",
        "their",
        "time",
        "up",
        "use",
        "your",
        "how",
        "all",
        "any",
        "can",
        "do",
        "get",
        "if",
        "may",
        "new",
        "now",
        "old",
        "see",
        "two",
        "way",
        "who",
        "boy",
        "did",
        "number",
        "no",
        "long",
        "down",
        "day",
        "came",
        "made",
        "part",
    }

    # Simple stemming rules for common suffixes
    STEMMING_RULES = [
        ("ies", "y"),
        ("ied", "y"),
        ("ying", "y"),
        ("ing", ""),
        ("ly", ""),
        ("ed", ""),
        ("ies", "y"),
        ("ier", "y"),
        ("iest", "y"),
        ("s", ""),
        ("es", ""),
        ("er", ""),
        ("est", ""),
        ("tion", "t"),
        ("sion", "s"),
        ("ness", ""),
        ("ment", ""),
        ("able", ""),
        ("ible", ""),
        ("ful", ""),
        ("less", ""),
        ("ous", ""),
        ("ive", ""),
        ("al", ""),
        ("ic", ""),
        ("ize", ""),
        ("ise", ""),
        ("ate", ""),
        ("fy", ""),
        ("ify", ""),
    ]

    def __init__(self, tool_config, tooluniverse=None):
        """
        Initialize the Advanced Keyword-based Tool Finder.

        Args:
            tool_config (dict): Configuration dictionary for the tool
            tooluniverse: Reference to the ToolUniverse instance containing all tools
        """
        super().__init__(tool_config)
        self.tooluniverse = tooluniverse

        # Extract configuration
        self.name = tool_config.get("name", "ToolFinderKeyword")
        self.description = tool_config.get(
            "description", "Advanced keyword-based tool finder"
        )

        # Tool filtering settings
        self.exclude_tools = tool_config.get(
            "exclude_tools",
            tool_config.get("configs", {}).get(
                "exclude_tools",
                [
                    "Tool_RAG",
                    "Tool_Finder",
                    "Finish",
                    "CallAgent",
                    "ToolFinderLLM",
                    "ToolFinderKeyword",
                ],
            ),
        )
        self.include_categories = tool_config.get("include_categories", None)
        self.exclude_categories = tool_config.get("exclude_categories", None)

        # One finder serves every thread, and a search may replace the index below
        # field by field, so a second search must not read it meanwhile.
        self._search_lock = threading.RLock()
        # Initialize tool index for TF-IDF scoring
        self._tool_index = None
        # Identity of the tool set the current index was built from.
        self._index_key = None
        self._last_names: List[str] = []
        # Built alongside the index: term -> tool names, and the same for the
        # distinct type/category strings. Empty until the first index build.
        self._postings = TermPostings()
        self._type_postings = {}
        self._category_postings = {}
        self._name_word_postings = {}
        self._total_documents = 0
        self._avg_token_count = (
            0  # average raw token count, used for BM25 normalization
        )

    def _tokenize_and_normalize(
        self, text: str, stems: Optional["_Stems"] = None
    ) -> List[str]:
        """
        Tokenize text and apply normalization including stop word removal and stemming.

        Args:
            text (str): Input text to tokenize
            stems (_Stems, optional): Stems found so far, for a caller with many
                texts that share most of their words

        Returns
            List[str]: List of processed tokens
        """
        if not text:
            return []

        lower_text = text.lower()
        tokens = _WORD.findall(lower_text)
        # Index hyphenated biomedical identifiers in their compound form too
        # (e.g. "il-6" as "il6"), unless that is already present.
        if "-" in lower_text:
            for hyphenated in _HYPHENATED.findall(lower_text):
                compound = hyphenated.replace("-", "")
                if compound not in tokens:
                    tokens.append(compound)

        if stems is None:
            stems = _Stems(self)
        return list(filter(None, map(stems.__getitem__, tokens)))

    def _apply_stemming(self, word: str) -> str:
        """
        Apply basic stemming rules to reduce words to their root form.

        Args:
            word (str): Word to stem

        Returns
            str: Stemmed word
        """
        if len(word) <= 3:
            return word

        # Drop the plural before the suffix rules, which apply only one rule per
        # word: "interactions" lost its "s" and stopped at "interaction", while
        # "interaction" became "interact", so neither form found the other.
        if word.endswith("viruses"):
            word = word[:-2]
        elif word.endswith(("alyses", "theses", "gnoses", "stases")):
            word = word[:-2] + "is"
        # Words that only look plural. "apis" and "dois" are plurals, so a short word
        # or another "-is" ending is not enough.
        if word.endswith(("ss", "us")) or (
            len(word) > 4 and word.endswith(("sis", "tis", "xis"))
        ):
            return word
        if word.endswith("ies") and len(word) > 5:
            word = word[:-3] + "y"
        elif word.endswith(("sses", "xes", "ches", "shes")):
            word = word[:-2]
        elif word.endswith("s"):
            word = word[:-1]
        # "caches" is "cache" but "searches" is "search"; without the "e" both agree.
        if word.endswith("che"):
            word = word[:-1]

        for suffix, replacement in self.STEMMING_RULES:
            if word.endswith(suffix) and len(word) > len(suffix) + 2:
                return word[: -len(suffix)] + replacement

        return word

    def _extract_phrases(
        self, tokens: List[str], max_phrase_length: int = 3
    ) -> List[str]:
        """
        Extract meaningful phrases from tokens for better semantic matching.

        Args:
            tokens (List[str]): Tokenized words
            max_phrase_length (int): Maximum length of phrases to extract

        Returns
            List[str]: List of phrases and individual tokens
        """
        phrases = []

        # Add individual tokens
        phrases.extend(tokens)

        # Add bigrams and trigrams
        for length in range(2, min(max_phrase_length + 1, len(tokens) + 1)):
            phrases.extend(map(" ".join, zip(*(tokens[i:] for i in range(length)))))

        return phrases

    def _make_index_key(self, tools: List[Dict]) -> frozenset:
        """
        Identity of the tool set an index is built from.

        Used to decide whether a cached index can be reused. Tool counts are
        not enough: two different category filters can select the same number
        of tools.

        Args:
            tools (List[Dict]): List of tool configurations

        Returns
            frozenset: Names of the tools that would be indexed
        """
        return frozenset([tool.get("name", "") for tool in tools]).difference(
            self.exclude_tools
        )

    def _build_tool_index(self, tools: List[Dict]) -> None:
        """
        Build TF-IDF index for all tools to enable efficient relevance scoring.

        Args:
            tools (List[Dict]): List of tool configurations
        """
        self._tool_index = _ToolIndex()
        self._index_key = self._make_index_key(tools)
        # term -> [(tool name, term frequency)]. Scoring walks these postings, so
        # it touches only the (query term, tool) pairs that exist. Scoring tool by
        # tool instead means looking up every query term in every tool: on this
        # catalogue that is about 84,000 lookups per query to find 2,600 matches.
        self._postings = TermPostings()
        # Distinct type/category strings -> tool names, for the exact-match bonus
        # branch that tests the query against those fields.
        self._type_postings = defaultdict(list)
        self._category_postings = defaultdict(list)
        # The exact-match bonus compares raw query words against the raw
        # underscore-separated words of a tool name, without tokenizing, stemming
        # or dropping stop words. A tool can therefore earn a bonus on a word the
        # term index never stored, so those words get their own postings.
        self._name_word_postings = defaultdict(list)
        self._total_documents = 0
        stems = _Stems(self)

        for tool in tools:
            tool_name = tool.get("name", "")
            if tool_name in self.exclude_tools:
                continue

            # Combine tool metadata for indexing
            searchable_text = " ".join(
                [
                    tool.get("name", ""),
                    tool.get("description", ""),
                    tool.get("type", ""),
                    tool.get("category", ""),
                    # Include parameter names and descriptions
                    " ".join(self._extract_parameter_text(peek(tool, "parameter", {}))),
                ]
            )

            # Tokenize and extract phrases
            tokens = self._tokenize_and_normalize(searchable_text, stems)
            phrases = self._extract_phrases(tokens)

            self._tool_index[tool_name] = {
                "tool": tool,
                "total_terms": len(phrases),
                # raw_token_count stores word-only length for document-length
                # normalization; using phrase count would unfairly penalize tools
                # with longer descriptions that generate more bigrams/trigrams.
                "raw_token_count": len(tokens),
            }

            self._postings.add(tool_name, Counter(phrases))

            fields = self._match_fields(tool)
            if fields["type_lower"]:
                self._type_postings[fields["type_lower"]].append(tool_name)
            if fields["category_lower"]:
                self._category_postings[fields["category_lower"]].append(tool_name)
            for word in fields["name_words"]:
                if len(word) >= 3:
                    self._name_word_postings[word].append(tool_name)

            self._total_documents += 1

        self._postings.freeze()

        # Not left to the first query that needs them: in a server that forks after a
        # first search, every process then made and kept its own.
        self._tool_index.prepare()

        # Compute average raw token count across all indexed documents.
        # Used as the normalization baseline in BM25-style scoring.
        if self._total_documents > 0:
            total_tokens = sum(v["raw_token_count"] for v in self._tool_index.values())
            self._avg_token_count = total_tokens / self._total_documents
        else:
            self._avg_token_count = 1

    def _match_fields(self, tool: Dict) -> Dict[str, object]:
        """Lowercased tool fields that the exact-match bonus compares against.

        Args:
            tool (Dict): Tool configuration

        Returns
            Dict[str, object]: Lowercased name, the name split into its
                underscore-separated words, and lowercased description, type and
                category.
        """
        name_lower = (tool.get("name", "") or "").lower()
        return {
            "name_lower": name_lower,
            "name_words": frozenset(name_lower.split("_")),
            "desc_lower": (tool.get("description", "") or "").lower(),
            "type_lower": (tool.get("type", "") or "").lower(),
            "category_lower": (tool.get("category", "") or "").lower(),
        }

    def _query_match_forms(self, query: str):
        """Query shapes the exact-match bonus needs, derived once per search.

        Args:
            query (str): Original query string

        Returns
            tuple: (lowercased query, underscore-normalized query, query words)
        """
        query_lower = query.lower()
        return query_lower, query_lower.replace(" ", "_"), query_lower.split()

    def _score_terms(self, query_phrases: List[str]) -> Dict[str, float]:
        """BM25 scores for every tool that shares at least one term with the query.

        Walks the postings term by term and accumulates into the tools they name,
        which visits only the (term, tool) pairs that exist. The formula is
        documented on :meth:`_calculate_tfidf_score`.

        Args:
            query_phrases (List[str]): Processed query terms and phrases

        Returns
            Dict[str, float]: Tool name -> BM25 score, omitting tools that match
                no term at all.
        """
        # BM25 hyperparameters
        k1 = 1.5  # term-frequency saturation: higher = more weight for repeated terms
        b = 0.75  # document-length normalization strength: 0 = no normalization, 1 = full
        # Discount factor for multi-word phrases: bigrams are worth phrase_discount
        # of a unigram's contribution, trigrams phrase_discount^2, etc. This prevents
        # rare high-IDF n-grams from dominating single-token matches.
        phrase_discount = 0.3

        postings = self._postings
        total_documents = self._total_documents
        avgdl = max(self._avg_token_count, 1)
        lengths = self._tool_index.lengths

        scores: Dict[str, float] = {}
        for term, query_freq in Counter(query_phrases).items():
            hits = postings.get(term)
            if not hits:
                continue

            # log(total docs / docs containing the term), smoothed so that a term
            # in every document does not come to log(1) = 0.
            idf = math.log((total_documents + 1) / (len(hits) + 0.5))
            # A unigram carries full weight, a bigram phrase_discount, a trigram
            # phrase_discount squared.
            phrase_weight = phrase_discount ** term.count(" ")
            term_weight = idf * math.log(1 + query_freq) * phrase_weight

            for tool_name, tf in hits:
                dl = lengths[tool_name]
                bm25_tf = (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl))
                scores[tool_name] = scores.get(tool_name, 0.0) + term_weight * bm25_tf
        return scores

    def _exact_match_bonuses(self, forms) -> Dict[str, float]:
        """Exact-match bonus of every tool that can earn one for this query.

        The same numbers as asking :meth:`_exact_match_bonus` about each tool in the
        catalogue. Most of these tools only share a word with the query, and for
        those the bonus is added up here from the word postings. The few that match
        in another way are found by substring tests and get the full rules.

        Args:
            forms (tuple): Output of ``_query_match_forms``

        Returns
            Dict[str, float]: Tool name -> bonus; every other tool has none
        """
        query_lower, query_underscored, query_words = forms
        index = self._tool_index
        bonuses: Dict[str, float] = {}

        for word in query_words:
            if len(word) >= 3 and word in self._name_word_postings:
                weight = 0.3 * math.log(1 + len(word))
                for name in set(self._name_word_postings[word]):
                    bonuses[name] = bonuses.get(name, 0.0) + weight

        # A name in the query or the query in a name, with spaces and underscores
        # alike: a little more than the rules accept, and they decide below.
        full_rules = [
            name
            for name, form in zip(index.names, index.name_forms)
            if form and form in query_underscored
        ]
        found = list(index.joined_names.containing(query_underscored))
        if len(query_words) > 1:
            found += index.joined_descriptions.containing(" ".join(query_words))
        full_rules += [index.names[number] for number in found]
        for field_postings in (self._type_postings, self._category_postings):
            for value, hits in field_postings.items():
                if query_lower in value:
                    full_rules += hits

        for name in full_rules:
            fields = self._match_fields(index[name]["tool"])
            bonuses[name] = self._exact_match_bonus(forms, fields)
        return bonuses

    def _extract_parameter_text(self, parameter_schema: Dict) -> List[str]:
        """
        Extract searchable text from parameter schema.

        Only parameter **names** are indexed (not their free-text descriptions).
        Parameter descriptions often contain boilerplate phrases like
        "Whether to include usage examples and quick start guide" that
        appear identically across many tools, inflating term frequencies for
        words like "guide" and producing false matches for domain-specific
        queries (e.g. "CRISPR guide RNA design"). Parameter names (e.g.
        "sequence_type", "gene_id", "format") are more discriminating and
        carry genuine signal about tool capabilities.

        Args:
            parameter_schema (Dict): Tool parameter schema

        Returns
            List[str]: List of parameter name text elements
        """
        text_elements = []

        if isinstance(parameter_schema, dict):
            properties = parameter_schema.get("properties", {})
            for prop_name in properties.keys():
                text_elements.append(prop_name)

        return text_elements

    def _calculate_tfidf_score(self, query_terms: List[str], tool_name: str) -> float:
        """
        Calculate BM25-based relevance score for a tool given query terms.

        BM25 (Best Match 25) is a bag-of-words retrieval function that improves
        on plain TF-IDF by incorporating document-length normalization directly
        into the term-frequency saturation formula. This eliminates the bias
        where short tool descriptions (few tokens) score disproportionately
        high because their TF values are inflated by a small denominator.

        BM25 term score for a single term t in document d:
            IDF(t) * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avgdl))

        where:
            tf    = raw count of term in document
            dl    = document length (raw token count, not phrase count)
            avgdl = average document length across all indexed tools
            k1    = term-frequency saturation parameter (default 1.5)
            b     = document-length normalization strength (default 0.75)

        Using raw_token_count (word-only length, without bigrams/trigrams) as
        dl so that phrase expansion does not double-penalize longer documents.

        Args:
            query_terms (List[str]): Processed query terms and phrases
            tool_name (str): Name of the tool to score

        Returns
            float: BM25 relevance score
        """
        return self._score_terms(query_terms).get(tool_name, 0.0)

    def _calculate_exact_match_bonus(self, query: str, tool: Dict) -> float:
        """
        Calculate bonus score for exact matches in tool name or key phrases.

        Tool names use underscores as word separators (e.g. "BLAST_nucleotide_search"),
        so the query is also checked in its underscore-normalized form so that
        "UniProt search" correctly matches "uniprot_search".

        Individual query tokens are also checked against the tool name so that
        a query like "sequence alignment BLAST" gives a bonus to BLAST_nucleotide_search
        even though the full query string does not appear literally in the name.

        Args:
            query (str): Original query string
            tool (Dict): Tool configuration

        Returns
            float: Exact match bonus score
        """
        return self._exact_match_bonus(
            self._query_match_forms(query), self._match_fields(tool)
        )

    def _exact_match_bonus(self, forms, fields) -> float:
        """Exact-match bonus from pre-derived query shapes and tool fields.

        Args:
            forms (tuple): Output of ``_query_match_forms``
            fields (dict): Output of ``_match_fields``

        Returns
            float: Exact match bonus score
        """
        query_lower, query_underscored, query_words = forms
        tool_name = fields["name_lower"]
        tool_desc = fields["desc_lower"]

        bonus = 0.0

        # Full query (space or underscore form) appears in or equals tool name.
        # Give a larger bonus when the query maps exactly to the tool name
        # (e.g. "UniProt search" → "uniprot_search" == "uniprot_search") versus
        # when the query is merely a prefix of a longer tool name
        # (e.g. "uniprot_search" ⊂ "uniprot_search_uniparc").
        if query_lower == tool_name or query_underscored == tool_name:
            # Exact whole-name match: highest bonus
            bonus += 3.0
        elif (
            query_lower in tool_name
            or tool_name in query_lower
            or query_underscored in tool_name
            or tool_name in query_underscored
        ):
            bonus += 2.0
        else:
            # Partial bonus: count how many individual query tokens appear as
            # exact word-components of the tool name (tool names are
            # underscore-separated, e.g. "BLAST_nucleotide_search" splits into
            # ["blast", "nucleotide", "search"]). Using word-boundary matching
            # prevents "alignment" from matching only because it is a substring
            # of "rfam_get_alignment" — the token must be an entire word in the
            # name. Each matching token adds a small bonus scaled by its length
            # to favour specific acronyms (e.g. "blast") over generic words.
            tool_name_words = fields["name_words"]
            token_bonus = 0.0
            for word in query_words:
                if len(word) >= 3 and word in tool_name_words:
                    # Weight by word length: longer/rarer words carry more signal
                    token_bonus += 0.3 * math.log(1 + len(word))
            bonus += token_bonus

        # Exact phrase matches in description
        if len(query_words) > 1:
            query_phrase = " ".join(query_words)
            if query_phrase in tool_desc:
                bonus += 1.5

        # Category or type exact matches
        tool_type = fields["type_lower"]
        tool_category = fields["category_lower"]

        if query_lower in tool_type or query_lower in tool_category:
            bonus += 1.0

        return bonus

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

        This method matches the interface of other tool finders to ensure
        seamless replacement. It uses keyword-based search instead of embedding similarity.

        Args:
            message (str, optional): Query message to find tools for. Required if picked_tool_names is None.
            picked_tool_names (list, optional): Pre-selected tool names to process. Required if message is None.
            rag_num (int, optional): Number of tools to return after filtering. Defaults to 5.
            return_call_result (bool, optional): If True, returns both prompts and tool names. Defaults to False.
            categories (list, optional): List of tool categories to filter by.

        Returns
            str or tuple:
                - If return_call_result is False: Tool prompts as a formatted string
                - If return_call_result is True: Tuple of (tool_prompts, tool_names)

        Raises:
            AssertionError: If both message and picked_tool_names are None
        """
        if picked_tool_names is None:
            assert picked_tool_names is not None or message is not None

            # Use keyword-based tool search (directly call JSON search to avoid recursion)
            search_result = self._run_json_search(
                {
                    "description": message,
                    "categories": categories,
                    "limit": rag_num,
                    "indent": None,
                }
            )

            # Parse JSON result to extract tool names
            try:
                result_data = json.loads(search_result)
                if result_data.get("error"):
                    picked_tool_names = []
                else:
                    picked_tool_names = [
                        tool["name"] for tool in result_data.get("tools", [])
                    ]
            except json.JSONDecodeError:
                picked_tool_names = []

        # Filter out special tools (matching original behavior)
        picked_tool_names_no_special = []
        for tool in picked_tool_names:
            if tool not in self.exclude_tools:
                picked_tool_names_no_special.append(tool)
        picked_tool_names_no_special = picked_tool_names_no_special[:rag_num]
        picked_tool_names = picked_tool_names_no_special[:rag_num]

        # Get tool objects and prepare prompts (matching original behavior)
        picked_tools = self.tooluniverse.get_tool_specification_by_names(
            picked_tool_names
        )
        picked_tools_prompt = self.tooluniverse.prepare_tool_prompts(picked_tools)

        if return_call_result:
            return picked_tools_prompt, picked_tool_names
        return picked_tools_prompt

    def run(self, arguments):
        """
        Find tools using advanced keyword-based search with NLP processing and TF-IDF scoring.

        This method provides a unified interface compatible with other tool finders.

        Args:
            arguments (dict): Dictionary containing:
                - description (str): Search query string (unified parameter name)
                - categories (list, optional): List of categories to filter by
                - limit (int, optional): Maximum number of results to return (default: 10)
                - picked_tool_names (list, optional): Pre-selected tool names to process
                - return_call_result (bool, optional): Whether to return both prompts and names. Defaults to False.

        Returns
            str or tuple:
                - If return_call_result is False: Tool prompts as a formatted string
                - If return_call_result is True: Tuple of (tool_prompts, tool_names)
        """
        # Extract parameters for compatibility
        description = arguments.get("description", arguments.get("query", ""))
        limit = arguments.get("limit", 10)
        # Default False: find_tools() is the default path (returns a list of tool dicts).
        # Pass True to get (prompts, names) tuple; pass None to use _run_json_search().
        return_call_result = arguments.get("return_call_result", False)
        categories = arguments.get("categories", None)
        picked_tool_names = arguments.get("picked_tool_names", None)

        # If return_call_result is a bool, delegate to find_tools (original interface).
        # If None is explicitly passed, use the JSON search interface.
        if return_call_result is not None:
            return self.find_tools(
                message=description,
                picked_tool_names=picked_tool_names,
                rag_num=limit,
                return_call_result=return_call_result,
                categories=categories,
            )

        # Explicit None: use JSON-based interface (used by CLI directly)
        return self._run_json_search(arguments)

    def _run_json_search(self, arguments):
        """
        Original JSON-based search implementation for backward compatibility.

        Args:
            arguments (dict): Search arguments. "indent" is that of the JSON text;
                None is quicker, for a caller that parses it.

        Returns
            str: JSON string containing search results with relevance scores
        """
        with self._search_lock:
            return self._search(arguments)

    def _search(self, arguments):
        """The search itself; the caller holds ``_search_lock``."""
        try:
            # Extract arguments with unified parameter names
            query = arguments.get(
                "description", arguments.get("query", "")
            )  # Support both names for compatibility
            categories = arguments.get("categories", None)
            limit = arguments.get("limit", 10)
            offset = arguments.get("offset", 0) or 0

            if not query:
                return json.dumps(
                    {
                        "error": "Description parameter is required",
                        "query": query,
                        "tools": [],
                    },
                    indent=2,
                )

            # Feature-R13A-08: queries that look like exact tool names (e.g.
            # "BioGRID_get_chemical_interactions") tokenize to nothing because
            # underscores are treated as separators that produce stop-word-only
            # tokens.  Replacing underscores with spaces lets the NLP pipeline
            # extract the meaningful words ("BioGRID", "chemical", "interactions").
            # Feature-R15B-02: preserve original query for transparency in processing_info.
            query_submitted = query
            if "_" in query:
                query = query.replace("_", " ")

            # Ensure categories is None or a list (handle validation issue)
            if categories is not None and not isinstance(categories, list):
                categories = None

            # Get all tools from tooluniverse
            if not self.tooluniverse:
                return json.dumps(
                    {
                        "error": "ToolUniverse not available",
                        "query": query,
                        "tools": [],
                    },
                    indent=2,
                )

            # AUTO-LOAD: If tools not fully loaded, load them now
            # Check if tools are not loaded or only partially loaded (< 100 tools means incomplete)
            if len(self.tooluniverse.all_tool_dict) < 100:
                self.tooluniverse.logger.info(
                    f"Tool_Finder_Keyword: Only {len(self.tooluniverse.all_tool_dict)} tools loaded, loading all tools now..."
                )
                # Force full load by clearing filters and loading everything
                self.tooluniverse.load_tools(include_tools=None, tool_type=None)

            all_tools = self.tooluniverse.return_all_loaded_tools(copy_tools=False)

            # Tools with unmet ``required_api_keys`` are deliberately excluded
            # from execution, but they must remain discoverable. Merge the
            # loader's discovery-only copies without changing ``all_tool_dict``.
            gated_configs = getattr(
                self.tooluniverse, "_excluded_api_key_tool_configs", {}
            )
            # Each name is read once per query and carried along: the steps below
            # all go by name, and the catalogue holds thousands of tools.
            names = [tool.get("name", "") for tool in all_tools]
            loaded_names = set(names)
            for name, config in gated_configs.items():
                if name not in loaded_names:
                    all_tools.append(config)
                    names.append(config.get("name", ""))

            # Filter by categories if specified
            if categories:
                categories_set = set(categories)
                filtered_tools = [
                    t for t in all_tools if t.get("category") in categories_set
                ]
                names = [tool.get("name", "") for tool in filtered_tools]
            else:
                filtered_tools = all_tools

            # Build search index if not already built or if tools changed.
            # The comparison is on the indexed tool set, not its size: two
            # `categories=[...]` filters of equal size used to reuse each
            # other's index, so every tool in the second category scored 0.0.
            # The names of the last search are compared first: they are nearly always
            # the same, and that is quicker to see than making the key.
            names = [tool.get("name", "") for tool in filtered_tools]
            if self._tool_index is None or (
                names != self._last_names
                and self._index_key != self._make_index_key(filtered_tools)
            ):
                self._build_tool_index(filtered_tools)
            self._last_names = names

            # Process query using NLP techniques
            query_tokens = self._tokenize_and_normalize(query)
            query_phrases = self._extract_phrases(query_tokens)

            if not query_tokens and not query_phrases:
                # Feature-R13B-01: return standard schema so programmatic consumers
                # can always read total_matches without branching on "error" key.
                return json.dumps(
                    {
                        "query": query,
                        "search_method": "Advanced keyword matching (TF-IDF + NLP)",
                        "total_matches": 0,
                        "limit": limit,
                        "offset": offset,
                        "has_more": False,
                        "categories_filtered": categories,
                        "processing_info": {
                            "query_tokens": 0,
                            "query_phrases": 0,
                            "indexed_tools": getattr(self, "_total_documents", 0),
                            "warning": "No meaningful search terms found in query",
                            **(
                                {
                                    "query_submitted": query_submitted,
                                    "query_normalized": query,
                                }
                                if query_submitted != query
                                else {}
                            ),
                        },
                        "tools": [],
                    },
                    indent=2,
                )

            # Score the query against the postings and add the exact-match bonuses.
            # Every tool in neither scores zero and is dropped.
            scores = self._score_terms(query_phrases)
            bonuses = self._exact_match_bonuses(self._query_match_forms(query))
            for name, bonus in bonuses.items():
                scores[name] = scores.get(name, 0.0) + bonus

            # In catalogue order, so that tools with equal scores keep it: it is the
            # tie-break the sort below relies on.
            hits = [
                (score, tool)
                for score, tool in zip(map(scores.get, names), filtered_tools)
                if score is not None and score > 0
            ]
            if self.include_categories:
                hits = [
                    hit
                    for hit in hits
                    if hit[1].get("category", "unknown") in self.include_categories
                ]
            if self.exclude_categories:
                hits = [
                    hit
                    for hit in hits
                    if hit[1].get("category", "unknown") not in self.exclude_categories
                ]

            # Sort by relevance score (highest first) and limit results. A query matches
            # most of the catalogue, so round and sort only what can be on this page:
            # rounding moves a score by at most 0.00005.
            total_scored = len(hits)
            page = []
            if limit > 0:
                end = offset + limit
                if hits and offset >= 0:
                    lowest = sorted([score for score, _ in hits])[-end:][0] - 0.0002
                    hits = [hit for hit in hits if hit[0] >= lowest]
                ranked = [(round(score, 4), tool) for score, tool in hits]
                ranked.sort(key=lambda hit: hit[0], reverse=True)
                page = ranked[offset:end]

            matching_tools = []
            for relevance_score, tool in page:
                # tool name is already shortened (primary identifier)
                tool_name = tool.get("name", "")
                tool_info = {
                    "name": tool_name,
                    "description": tool.get("description", ""),
                    "type": tool.get("type", ""),
                    "category": tool.get("category", "unknown"),
                    "parameters": peek(tool, "parameter", {}),
                    # Feature-R12B-03/R13B-04: removed top-level "required" field —
                    # it was always [] (the real list lives inside parameters.required).
                    "relevance_score": relevance_score,
                }
                missing_keys = getattr(
                    self.tooluniverse, "_excluded_api_key_tools", {}
                ).get(tool_name)
                if missing_keys:
                    tool_info["available"] = False
                    tool_info["missing_api_keys"] = list(missing_keys)
                matching_tools.append(tool_info)

            has_more = (
                total_scored > offset  # limit=0: items exist at this offset
                if limit == 0
                else (
                    limit is not None and (offset + len(matching_tools)) < total_scored
                )
            )
            return json.dumps(
                {
                    "query": query,
                    "search_method": "Advanced keyword matching (TF-IDF + NLP)",
                    "total_matches": total_scored,
                    "limit": limit,
                    "offset": offset,
                    "has_more": has_more,
                    # Feature-R19A-02: include next_offset so pipelines don't recompute
                    # offset + len(tools). Feature-23A-02: when limit=0 and has_more=True,
                    # set next_offset=0 so callers can pass it directly as --offset.
                    "next_offset": (offset + len(matching_tools))
                    if (has_more and limit != 0)
                    else (0 if has_more else None),
                    "categories_filtered": categories,
                    "processing_info": {
                        "query_tokens": len(query_tokens),
                        "query_phrases": len(query_phrases),
                        "indexed_tools": self._total_documents,
                        "gated_tools_indexed": len(gated_configs),
                        # Feature-R15B-02: expose original vs normalized query when underscore
                        # normalization was applied, so callers can detect the transformation.
                        **(
                            {
                                "query_submitted": query_submitted,
                                "query_normalized": query,
                            }
                            if query_submitted != query
                            else {}
                        ),
                    },
                    "tools": matching_tools,
                },
                indent=arguments.get("indent", 2),
            )

        except Exception as e:
            return json.dumps(
                {
                    "error": f"Advanced keyword search error: {str(e)}",
                    "query": arguments.get("query", ""),
                    "tools": [],
                },
                indent=2,
            )


# # Tool configuration for ToolUniverse registration
# TOOL_CONFIG = {
#     "name": "ToolFinderKeyword",
#     "description": "Advanced keyword-based tool finder using NLP techniques, TF-IDF scoring, and semantic phrase matching for precise tool discovery",
#     "type": "tool_finder_keyword",
#     "category": "tool_finder",
#     "parameter": {
#         "type": "object",
#         "properties": {
#             "query": {
#                 "type": "string",
#                 "description": "Search query describing the desired functionality. Uses advanced NLP processing including tokenization, stop word removal, and stemming."
#             },
#             "categories": {
#                 "type": "array",
#                 "items": {"type": "string"},
#                 "description": "Optional list of tool categories to filter by"
#             },
#             "limit": {
#                 "type": "integer",
#                 "description": "Maximum number of tools to return, ranked by TF-IDF relevance score (default: 10)",
#                 "default": 10
#             }
#         },
#         "required": ["query"]
#     },
#     "configs": {
#         "exclude_tools": [
#             "Tool_RAG", "Tool_Finder", "Finish", "CallAgent",
#             "ToolFinderLLM", "ToolFinderKeyword"
#         ],
#         "features": [
#             "tokenization", "stop_word_removal", "stemming",
#             "phrase_extraction", "tfidf_scoring", "exact_match_bonus"
#         ]
#     }
# }
