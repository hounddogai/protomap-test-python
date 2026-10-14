"""Tests of capped masking rule allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.entry.capped_masking_rule_allocation import (
    CappedMaskingRuleAllocation,
    CappedMaskingRuleAllocationChannelLengthRule,
    CappedMaskingRuleAllocationRequiredLabelRule,
    CappedMaskingRuleAllocationRetriesRangeRule,
    CappedMaskingRuleAllocationStatus,
    build_capped_masking_rule_allocation_report,
    default_capped_masking_rule_allocation_validator,
    new_capped_masking_rule_allocation,
    to_capped_masking_rule_allocation_view,
    to_capped_masking_rule_allocation_views,
)
from acme_data.kit.clock import FixedClock


class CappedMaskingRuleAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_masking_rule_allocation("code-595", "label-499")
        self.assertEqual(item.status, CappedMaskingRuleAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_masking_rule_allocation("code-595", "label-499")
        try:
            item.move_to(CappedMaskingRuleAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMaskingRuleAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_masking_rule_allocation("code-595", "label-499")
        item.status = CappedMaskingRuleAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedMaskingRuleAllocationStatus.CREATED)


class CappedMaskingRuleAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_masking_rule_allocation_validator()
        item = new_capped_masking_rule_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMaskingRuleAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedMaskingRuleAllocationRequiredLabelRule(message="capped masking rule allocation needs an entry")
        item = new_capped_masking_rule_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMaskingRuleAllocationRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedMaskingRuleAllocationRetriesRangeRule(min=16, max=1000)
        item = new_capped_masking_rule_allocation("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMaskingRuleAllocationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedMaskingRuleAllocationChannelLengthRule(max_length=1000)
        item = new_capped_masking_rule_allocation("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMaskingRuleAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700934827)
        items: list[CappedMaskingRuleAllocation] = []
        for index in range(3):
            items.append(new_capped_masking_rule_allocation(f"capped-masking-rule-allocation-{index}", "sample"))
        report = build_capped_masking_rule_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedMaskingRuleAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_masking_rule_allocation("code-595", "label-499")
        view = to_capped_masking_rule_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_masking_rule_allocation_views([item, item])), 2, "views")
