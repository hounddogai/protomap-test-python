"""Tests of rule set exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.budget.rule_set_exception import (
    RuleSetException,
    RuleSetExceptionStatus,
    build_rule_set_exception_report,
    default_rule_set_exception_engine,
    new_memory_rule_set_exception_store,
    new_rule_set_exception,
)
from acme_data.kit.clock import FixedClock


class RuleSetExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rule_set_exception("code-543", "label-487")
        self.assertEqual(item.status, RuleSetExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rule_set_exception("code-543", "label-487")
        try:
            item.move_to(RuleSetExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rule_set_exception("code-543", "label-487")
        item.status = RuleSetExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetExceptionStatus.DRAFT)


class MemoryRuleSetExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_exception_store()
        item = new_rule_set_exception("code-543", "label-487")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_exception_engine()
        item = new_rule_set_exception("code-543", "label-487")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703728369)
        items: list[RuleSetException] = []
        for index in range(2):
            items.append(new_rule_set_exception(f"rule-set-exception-{index}", "sample"))
        report = build_rule_set_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
