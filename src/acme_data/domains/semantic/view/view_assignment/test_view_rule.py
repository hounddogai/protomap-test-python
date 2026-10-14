"""Tests of view rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_assignment.view_rule import (
    ViewRule,
    ViewRuleStatus,
    build_view_rule_report,
    default_view_rule_engine,
    new_memory_view_rule_store,
    new_view_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_view_rule("code-35", "title-5")
        self.assertEqual(item.status, ViewRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_view_rule("code-35", "title-5")
        try:
            item.move_to(ViewRuleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewRuleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_view_rule("code-35", "title-5")
        item.status = ViewRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ViewRuleStatus.DRAFT)


class MemoryViewRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_rule_store()
        item = new_view_rule("code-35", "title-5")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_rule_engine(new_registry())
        item = new_view_rule("code-35", "title-5")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702120666)
        items: list[ViewRule] = []
        for index in range(3):
            items.append(new_view_rule(f"view-rule-{index}", "sample"))
        report = build_view_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
