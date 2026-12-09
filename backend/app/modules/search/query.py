"""Query normalization, tokenization, and safe tsquery/LIKE builders."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

MAX_SEARCH_TOKENS = 10

_WHITESPACE_RE = re.compile(r"\s+")
_WORD_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


@dataclass(frozen=True, slots=True)
class ParsedSearchQuery:
    """Normalized and sanitized representations of a user search query."""

    normalized: str
    exact_lower: str
    prefix_like: str
    tokens: tuple[str, ...]
    prefix_tsquery: str | None

    @property
    def is_empty(self) -> bool:
        """Return True when the query yielded no searchable tokens."""
        return self.prefix_tsquery is None


def normalize_search_query(raw_query: str) -> str:
    """Normalize Unicode compatibility forms and collapse whitespace runs."""
    if not raw_query:
        return ""
    normalized = unicodedata.normalize("NFKC", raw_query)
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def extract_search_tokens(normalized_query: str) -> list[str]:
    """Extract up to ``MAX_SEARCH_TOKENS`` Unicode alphanumeric tokens without operators."""
    if not normalized_query:
        return []
    return _WORD_TOKEN_RE.findall(normalized_query)[:MAX_SEARCH_TOKENS]


def build_prefix_tsquery(tokens: Sequence[str]) -> str | None:
    """Build a safe AND-combined prefix tsquery string (e.g. ``mira:* & sol:*``)."""
    sanitized: list[str] = []
    for token in tokens:
        for part in _WORD_TOKEN_RE.findall(unicodedata.normalize("NFKC", token)):
            sanitized.append(part)
            if len(sanitized) >= MAX_SEARCH_TOKENS:
                break
        if len(sanitized) >= MAX_SEARCH_TOKENS:
            break

    if not sanitized:
        return None
    return " & ".join(f"{token}:*" for token in sanitized)


def escape_like(value: str) -> str:
    """Escape LIKE special characters (``\\``, ``%``, ``_``) for literal matching."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_like_prefix(normalized_query: str) -> str:
    """Build a case-folded, escaped SQL LIKE prefix pattern."""
    return f"{escape_like(normalized_query.lower())}%"


def parse_search_query(raw_query: str) -> ParsedSearchQuery:
    """Parse raw user input into normalized, LIKE-safe, and tsquery-safe forms."""
    normalized = normalize_search_query(raw_query)
    tokens = tuple(extract_search_tokens(normalized))
    prefix_tsquery = build_prefix_tsquery(tokens)
    return ParsedSearchQuery(
        normalized=normalized,
        exact_lower=normalized.lower(),
        prefix_like=build_like_prefix(normalized) if normalized else "",
        tokens=tokens,
        prefix_tsquery=prefix_tsquery,
    )
