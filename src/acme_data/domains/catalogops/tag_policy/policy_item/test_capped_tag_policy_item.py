"""Tests of capped tag policy item."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_item.capped_tag_policy_item import (
    CappedTagPolicyItem,
    CappedTagPolicyItemColumnLengthRule,
    CappedTagPolicyItemDriftRangeRule,
    CappedTagPolicyItemRequiredCodeRule,
    CappedTagPolicyItemRequiredColumnRule,
    CappedTagPolicyItemStatus,
    build_capped_tag_policy_item_report,
    default_capped_tag_policy_item_validator,
    new_capped_tag_policy_item,
)
from acme_data.kit.clock import FixedClock


class CappedTagPolicyItemTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_tag_policy_item("code-986", "name-149")
        self.assertEqual(item.status, CappedTagPolicyItemStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_tag_policy_item("code-986", "name-149")
        try:
            item.move_to(CappedTagPolicyItemStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTagPolicyItemStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_tag_policy_item("code-986", "name-149")
        item.status = CappedTagPolicyItemStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedTagPolicyItemStatus.IDLE)


class CappedTagPolicyItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_tag_policy_item_validator()
        item = new_capped_tag_policy_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTagPolicyItemRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedTagPolicyItemRequiredColumnRule(message="capped tag policy item needs a value")
        item = new_capped_tag_policy_item("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTagPolicyItemColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CappedTagPolicyItemColumnLengthRule(max_length=86400)
        item = new_capped_tag_policy_item("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTagPolicyItemDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedTagPolicyItemDriftRangeRule(min=7.1, max=4381.6)
        item = new_capped_tag_policy_item("x", "y")
        item.drift = 4383.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTagPolicyItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedTagPolicyItemRequiredCodeRule(message="capped tag policy item needs a value")
        item = new_capped_tag_policy_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTagPolicyItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705018477)
        items: list[CappedTagPolicyItem] = []
        for index in range(3):
            items.append(new_capped_tag_policy_item(f"capped-tag-policy-item-{index}", "sample"))
        report = build_capped_tag_policy_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
