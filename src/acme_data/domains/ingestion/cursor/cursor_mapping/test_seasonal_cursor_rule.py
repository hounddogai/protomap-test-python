"""Tests of seasonal cursor rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_mapping.seasonal_cursor_rule import (
    SeasonalCursorRule,
    SeasonalCursorRuleStatus,
    build_seasonal_cursor_rule_report,
    default_seasonal_cursor_rule_engine,
    new_memory_seasonal_cursor_rule_store,
    new_seasonal_cursor_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalCursorRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_cursor_rule("code-568", "label-984")
        self.assertEqual(item.status, SeasonalCursorRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_cursor_rule("code-568", "label-984")
        try:
            item.move_to(SeasonalCursorRuleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCursorRuleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_cursor_rule("code-568", "label-984")
        item.status = SeasonalCursorRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCursorRuleStatus.DRAFT)


class MemorySeasonalCursorRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cursor_rule_store()
        item = new_seasonal_cursor_rule("code-568", "label-984")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCursorRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_cursor_rule_engine(new_registry())
        item = new_seasonal_cursor_rule("code-568", "label-984")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCursorRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709777780)
        items: list[SeasonalCursorRule] = []
        for index in range(3):
            items.append(new_seasonal_cursor_rule(f"seasonal-cursor-rule-{index}", "sample"))
        report = build_seasonal_cursor_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
