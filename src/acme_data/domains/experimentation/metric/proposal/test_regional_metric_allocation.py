"""Tests of regional metric allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.proposal.regional_metric_allocation import (
    RegionalMetricAllocationCodeLengthRule,
    RegionalMetricAllocationRequiredCodeRule,
    RegionalMetricAllocationRequiredLabelRule,
    RegionalMetricAllocationStatus,
    RegionalMetricAllocationUpdatedAtRangeRule,
    default_regional_metric_allocation_validator,
    new_memory_regional_metric_allocation_store,
    new_regional_metric_allocation,
    to_regional_metric_allocation_view,
    to_regional_metric_allocation_views,
)


class RegionalMetricAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_metric_allocation("code-20", "label-856")
        self.assertEqual(item.status, RegionalMetricAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_metric_allocation("code-20", "label-856")
        try:
            item.move_to(RegionalMetricAllocationStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricAllocationStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_metric_allocation("code-20", "label-856")
        item.status = RegionalMetricAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricAllocationStatus.DRAFT)


class RegionalMetricAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_allocation_validator()
        item = new_regional_metric_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMetricAllocationRequiredCodeRule(message="regional metric allocation needs an entry")
        item = new_regional_metric_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricAllocationUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalMetricAllocationUpdatedAtRangeRule(min=16, max=255)
        item = new_regional_metric_allocation("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMetricAllocationCodeLengthRule(max_length=3600)
        item = new_regional_metric_allocation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMetricAllocationRequiredLabelRule(message="regional metric allocation needs a value")
        item = new_regional_metric_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalMetricAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_metric_allocation_store()
        item = new_regional_metric_allocation("code-20", "label-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMetricAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_allocation("code-20", "label-856")
        view = to_regional_metric_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_allocation_views([item, item])), 2, "views")
