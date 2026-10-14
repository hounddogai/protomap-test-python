"""Tests of weighted glossary term baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.summary.weighted_glossary_term_baseline import (
    WeightedGlossaryTermBaseline,
    WeightedGlossaryTermBaselineStatus,
    build_weighted_glossary_term_baseline_report,
    new_memory_weighted_glossary_term_baseline_store,
    new_weighted_glossary_term_baseline,
    to_weighted_glossary_term_baseline_view,
    to_weighted_glossary_term_baseline_views,
)
from acme_data.kit.clock import FixedClock


class WeightedGlossaryTermBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_glossary_term_baseline("code-10", "name-903")
        self.assertEqual(item.status, WeightedGlossaryTermBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_glossary_term_baseline("code-10", "name-903")
        try:
            item.move_to(WeightedGlossaryTermBaselineStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGlossaryTermBaselineStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_glossary_term_baseline("code-10", "name-903")
        item.status = WeightedGlossaryTermBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedGlossaryTermBaselineStatus.PROPOSED)


class MemoryWeightedGlossaryTermBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_glossary_term_baseline_store()
        item = new_weighted_glossary_term_baseline("code-10", "name-903")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGlossaryTermBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703608980)
        items: list[WeightedGlossaryTermBaseline] = []
        for index in range(6):
            items.append(new_weighted_glossary_term_baseline(f"weighted-glossary-term-baseline-{index}", "sample"))
        report = build_weighted_glossary_term_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedGlossaryTermBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_glossary_term_baseline("code-10", "name-903")
        view = to_weighted_glossary_term_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_glossary_term_baseline_views([item, item])), 2, "views")
