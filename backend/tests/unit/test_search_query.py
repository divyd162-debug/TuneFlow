import pytest

from app.modules.search.query import (
    MAX_SEARCH_TOKENS,
    build_like_prefix,
    build_prefix_tsquery,
    escape_like,
    extract_search_tokens,
    normalize_search_query,
    parse_search_query,
)


class TestQueryNormalization:
    def test_empty_and_whitespace(self) -> None:
        assert normalize_search_query("") == ""
        assert normalize_search_query("   ") == ""
        assert normalize_search_query("\t\n  \r  ") == ""

    def test_collapses_internal_whitespace_and_preserves_case(self) -> None:
        assert normalize_search_query("  Mira   Solis\t\nLive  ") == "Mira Solis Live"

    def test_unicode_nfkc_and_non_english_text(self) -> None:
        assert normalize_search_query("Ｍｉｒａ\u3000Ｓｏｌｉｓ") == "Mira Solis"
        assert normalize_search_query("Cafe\u0301  東京\tナイト") == "Café 東京 ナイト"


class TestTokenExtraction:
    def test_single_and_multiple_words(self) -> None:
        assert extract_search_tokens("Mira") == ["Mira"]
        assert extract_search_tokens("Mira Solis Live") == ["Mira", "Solis", "Live"]

    def test_punctuation_underscores_and_hyphens(self) -> None:
        assert extract_search_tokens("lo-fi_beats! (2026)?") == ["lo", "fi", "beats", "2026"]
        assert extract_search_tokens("foo:bar & (baz)") == ["foo", "bar", "baz"]

    def test_unicode_words(self) -> None:
        assert extract_search_tokens("東京 ナイト Café") == ["東京", "ナイト", "Café"]

    def test_caps_at_max_search_tokens(self) -> None:
        words = " ".join(f"w{i}" for i in range(15))
        tokens = extract_search_tokens(words)
        assert len(tokens) == MAX_SEARCH_TOKENS
        assert tokens == [f"w{i}" for i in range(10)]

    def test_punctuation_only_returns_empty(self) -> None:
        assert extract_search_tokens("!!! ___ --- & | ( ) : *") == []


class TestPrefixTsquery:
    def test_mira_sol_expected_output(self) -> None:
        tokens = extract_search_tokens(normalize_search_query("mira sol"))
        assert build_prefix_tsquery(tokens) == "mira:* & sol:*"

    def test_empty_single_and_unicode_tokens(self) -> None:
        assert build_prefix_tsquery([]) is None
        assert build_prefix_tsquery(["mira"]) == "mira:*"
        assert build_prefix_tsquery(["東京", "Café"]) == "東京:* & Café:*"

    def test_max_token_cap_and_malicious_syntax(self) -> None:
        many = [f"t{i}" for i in range(15)]
        tsq = build_prefix_tsquery(many)
        assert tsq is not None
        assert len(tsq.split(" & ")) == MAX_SEARCH_TOKENS

        for payload in (
            ["foo:bar"],
            ["a & (b"],
            ["'; DROP TABLE tracks; --"],
            ["1' OR '1'='1"],
            ["100%_match"],
        ):
            result = build_prefix_tsquery(payload)
            assert result is not None
            assert "'" not in result
            assert ";" not in result
            assert "(" not in result

        assert build_prefix_tsquery(["---", "!!!"]) is None


class TestLikeEscaping:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("plain", "plain"),
            ("100%", "100\\%"),
            ("foo_bar", "foo\\_bar"),
            ("a\\b", "a\\\\b"),
            ("100%_\\match", "100\\%\\_\\\\match"),
        ],
    )
    def test_escape_like(self, raw: str, expected: str) -> None:
        assert escape_like(raw) == expected

    def test_build_like_prefix_lowercases_and_escapes(self) -> None:
        assert build_like_prefix("100%_Match\\Test") == "100\\%\\_match\\\\test%"

    def test_parse_search_query_handles_adversarial_inputs(self) -> None:
        empty = parse_search_query("   !!!___   ")
        assert empty.is_empty
        assert empty.prefix_tsquery is None

        sqli = parse_search_query("'; DROP TABLE tracks; --")
        assert not sqli.is_empty
        assert sqli.prefix_tsquery == "DROP:* & TABLE:* & tracks:*"
