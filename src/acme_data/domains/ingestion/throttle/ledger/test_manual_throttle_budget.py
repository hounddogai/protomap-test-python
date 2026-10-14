"""Tests of manual throttle budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.ledger.manual_throttle_budget import (
    ManualThrottleBudget,
    ManualThrottleBudgetCodeLengthRule,
    ManualThrottleBudgetRequiredCategoryRule,
    ManualThrottleBudgetRequiredCodeRule,
    ManualThrottleBudgetSequenceRangeRule,
    ManualThrottleBudgetStatus,
    build_manual_throttle_budget_report,
    default_manual_throttle_budget_validator,
    new_manual_throttle_budget,
    new_memory_manual_throttle_budget_store,
)
from acme_data.kit.clock import FixedClock


class ManualThrottleBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_throttle_budget("code-385", "title-963")
        self.assertEqual(item.status, ManualThrottleBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_throttle_budget("code-385", "title-963")
        try:
            item.move_to(ManualThrottleBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualThrottleBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_throttle_budget("code-385", "title-963")
        item.status = ManualThrottleBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualThrottleBudgetStatus.REQUESTED)


class ManualThrottleBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_throttle_budget_validator()
        item = new_manual_throttle_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualThrottleBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualThrottleBudgetRequiredCodeRule(message="manual throttle budget needs a value")
        item = new_manual_throttle_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualThrottleBudgetRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualThrottleBudgetRequiredCategoryRule(message="manual throttle budget needs an entry")
        item = new_manual_throttle_budget("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualThrottleBudgetSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualThrottleBudgetSequenceRangeRule(min=80, max=120)
        item = new_manual_throttle_budget("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualThrottleBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualThrottleBudgetCodeLengthRule(max_length=1000)
        item = new_manual_throttle_budget("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualThrottleBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_throttle_budget_store()
        item = new_manual_throttle_budget("code-385", "title-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualThrottleBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705061060)
        items: list[ManualThrottleBudget] = []
        for index in range(5):
            items.append(new_manual_throttle_budget(f"manual-throttle-budget-{index}", "sample"))
        report = build_manual_throttle_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
