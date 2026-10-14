"""Tests of text."""

from __future__ import annotations

import unittest

from acme_data.kit.text import (
    contains_any,
    fit,
    join_non_empty,
    mask_tail,
    normalize,
    slugify,
    truncate,
    word_count,
)


class TextTests(unittest.TestCase):
    def test_normalizes_case_and_space(self) -> None:
        self.assertEqual(normalize("  Mixed Case "), "mixed case", "normalizes case and space")

    def test_slugifies_names(self) -> None:
        self.assertEqual(slugify(" Spring  Sale 2026 "), "spring-sale-2026", "slugifies names")

    def test_truncates_long_values(self) -> None:
        self.assertEqual(truncate("abcdefghij", 6), "abc...", "truncates long values")

    def test_keeps_short_values(self) -> None:
        self.assertEqual(truncate("abc", 6), "abc", "keeps short values")

    def test_masks_all_but_the_tail(self) -> None:
        self.assertEqual(mask_tail("4111111111111111", 4), "************1111", "masks all but the tail")

    def test_counts_words(self) -> None:
        self.assertEqual(word_count("  one two  three "), 3, "counts words")

    def test_fits_to_a_width(self) -> None:
        self.assertEqual(fit("ab", 4), "ab  ", "fits to a width")

    def test_joins_only_non_empty_parts(self) -> None:
        self.assertEqual(join_non_empty(["a", " ", "b"], "/"), "a/b", "joined")
        self.assertTrue(contains_any("Late Fee", ["fee"]), "contains fee")
