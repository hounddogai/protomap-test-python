"""Tests of collections."""

from __future__ import annotations

import unittest

from acme_data.kit.collections import chunk, count_by, filter_items, unique_strings


class CollectionsTests(unittest.TestCase):
    def test_chunks_into_batches(self) -> None:
        items = [1, 2, 3, 4, 5, 6, 7]
        chunks: list[list[int]] = chunk(items, 3)
        self.assertEqual(len(chunks), 3, "chunks")
        self.assertEqual(len(chunks[2]), 1, "last chunk")

    def test_filters_and_counts(self) -> None:
        items = [4, 9, 15, 16, 23, 42]
        even: list[int] = filter_items(items, lambda n: n % 2 == 0)
        self.assertEqual(len(even), 3, "even")
        counts: dict[str, int] = count_by(items, lambda n: "big" if n > 10 else "small")
        self.assertEqual(counts.get("big", 0), 4, "big")

    def test_drops_repeated_strings(self) -> None:
        self.assertEqual(len(unique_strings(["a", "b", "a"])), 2, "unique")
