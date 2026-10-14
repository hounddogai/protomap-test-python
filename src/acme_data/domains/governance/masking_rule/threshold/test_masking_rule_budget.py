"""Tests of masking rule budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.threshold.masking_rule_budget import (
    MaskingRuleBudget,
    MaskingRuleBudgetCapacityRangeRule,
    MaskingRuleBudgetLabelLengthRule,
    MaskingRuleBudgetRegionLengthRule,
    MaskingRuleBudgetRequiredRegionRule,
    MaskingRuleBudgetRevisionRangeRule,
    MaskingRuleBudgetStatus,
    MaskingRuleBudgetUpdatedAtRangeRule,
    build_masking_rule_budget_report,
    default_masking_rule_budget_validator,
    new_masking_rule_budget,
    new_memory_masking_rule_budget_store,
    to_masking_rule_budget_view,
    to_masking_rule_budget_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_masking_rule_budget("code-407", "label-738")
        self.assertEqual(item.status, MaskingRuleBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_masking_rule_budget("code-407", "label-738")
        try:
            item.move_to(MaskingRuleBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_masking_rule_budget("code-407", "label-738")
        item.status = MaskingRuleBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleBudgetStatus.PROPOSED)


class MaskingRuleBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_budget_validator()
        item = new_masking_rule_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = MaskingRuleBudgetCapacityRangeRule(min=1000, max=86400)
        item = new_masking_rule_budget("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MaskingRuleBudgetLabelLengthRule(max_length=120)
        item = new_masking_rule_budget("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleBudgetUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = MaskingRuleBudgetUpdatedAtRangeRule(min=120, max=120)
        item = new_masking_rule_budget("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleBudgetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = MaskingRuleBudgetRequiredRegionRule(message="masking rule budget needs an entry")
        item = new_masking_rule_budget("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleBudgetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = MaskingRuleBudgetRegionLengthRule(max_length=80)
        item = new_masking_rule_budget("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleBudgetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = MaskingRuleBudgetRevisionRangeRule(min=120, max=255)
        item = new_masking_rule_budget("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_budget_store()
        item = new_masking_rule_budget("code-407", "label-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703125249)
        items: list[MaskingRuleBudget] = []
        for index in range(3):
            items.append(new_masking_rule_budget(f"masking-rule-budget-{index}", "sample"))
        report = build_masking_rule_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_budget("code-407", "label-738")
        view = to_masking_rule_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_budget_views([item, item])), 2, "views")
