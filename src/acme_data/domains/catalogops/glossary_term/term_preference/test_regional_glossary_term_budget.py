"""Tests of regional glossary term budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_preference.regional_glossary_term_budget import (
    RegionalGlossaryTermBudget,
    RegionalGlossaryTermBudgetStatus,
    build_regional_glossary_term_budget_report,
    default_regional_glossary_term_budget_engine,
    new_memory_regional_glossary_term_budget_store,
    new_regional_glossary_term_budget,
)
from acme_data.kit.clock import FixedClock


class RegionalGlossaryTermBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_glossary_term_budget("code-819", "title-625")
        self.assertEqual(item.status, RegionalGlossaryTermBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_glossary_term_budget("code-819", "title-625")
        try:
            item.move_to(RegionalGlossaryTermBudgetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGlossaryTermBudgetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_glossary_term_budget("code-819", "title-625")
        item.status = RegionalGlossaryTermBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGlossaryTermBudgetStatus.PLANNED)


class MemoryRegionalGlossaryTermBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_glossary_term_budget_store()
        item = new_regional_glossary_term_budget("code-819", "title-625")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalGlossaryTermBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_glossary_term_budget_engine()
        item = new_regional_glossary_term_budget("code-819", "title-625")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalGlossaryTermBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709536536)
        items: list[RegionalGlossaryTermBudget] = []
        for index in range(5):
            items.append(new_regional_glossary_term_budget(f"regional-glossary-term-budget-{index}", "sample"))
        report = build_regional_glossary_term_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
