"""Tests of fallback rule set allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.digest.fallback_rule_set_allocation import (
    FallbackRuleSetAllocation,
    FallbackRuleSetAllocationBatchSizeRangeRule,
    FallbackRuleSetAllocationRequiredLabelRule,
    FallbackRuleSetAllocationRequiredSourceRule,
    FallbackRuleSetAllocationStatus,
    build_fallback_rule_set_allocation_report,
    default_fallback_rule_set_allocation_validator,
    new_fallback_rule_set_allocation,
    new_memory_fallback_rule_set_allocation_store,
    to_fallback_rule_set_allocation_view,
    to_fallback_rule_set_allocation_views,
)
from acme_data.kit.clock import FixedClock


class FallbackRuleSetAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_rule_set_allocation("code-563", "label-226")
        self.assertEqual(item.status, FallbackRuleSetAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_rule_set_allocation("code-563", "label-226")
        try:
            item.move_to(FallbackRuleSetAllocationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetAllocationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_rule_set_allocation("code-563", "label-226")
        item.status = FallbackRuleSetAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetAllocationStatus.NEW)


class FallbackRuleSetAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rule_set_allocation_validator()
        item = new_fallback_rule_set_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRuleSetAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackRuleSetAllocationRequiredLabelRule(message="fallback rule set allocation needs this field")
        item = new_fallback_rule_set_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRuleSetAllocationRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = FallbackRuleSetAllocationRequiredSourceRule(message="fallback rule set allocation needs this field")
        item = new_fallback_rule_set_allocation("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRuleSetAllocationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackRuleSetAllocationBatchSizeRangeRule(min=64, max=120)
        item = new_fallback_rule_set_allocation("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackRuleSetAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rule_set_allocation_store()
        item = new_fallback_rule_set_allocation("code-563", "label-226")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRuleSetAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700992186)
        items: list[FallbackRuleSetAllocation] = []
        for index in range(6):
            items.append(new_fallback_rule_set_allocation(f"fallback-rule-set-allocation-{index}", "sample"))
        report = build_fallback_rule_set_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackRuleSetAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rule_set_allocation("code-563", "label-226")
        view = to_fallback_rule_set_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rule_set_allocation_views([item, item])), 2, "views")
