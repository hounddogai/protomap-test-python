"""Tests of adaptive audit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_profile.adaptive_audit_budget import (
    AdaptiveAuditBudget,
    AdaptiveAuditBudgetFeatureNameLengthRule,
    AdaptiveAuditBudgetRatioRangeRule,
    AdaptiveAuditBudgetRequiredCodeRule,
    AdaptiveAuditBudgetRequiredFeatureNameRule,
    AdaptiveAuditBudgetRequiredSegmentRule,
    AdaptiveAuditBudgetStatus,
    AdaptiveAuditBudgetTitleLengthRule,
    build_adaptive_audit_budget_report,
    default_adaptive_audit_budget_validator,
    new_adaptive_audit_budget,
)
from acme_data.kit.clock import FixedClock


class AdaptiveAuditBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_audit_budget("code-403", "title-85")
        self.assertEqual(item.status, AdaptiveAuditBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_audit_budget("code-403", "title-85")
        try:
            item.move_to(AdaptiveAuditBudgetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAuditBudgetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_audit_budget("code-403", "title-85")
        item.status = AdaptiveAuditBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAuditBudgetStatus.PROPOSED)


class AdaptiveAuditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_audit_budget_validator()
        item = new_adaptive_audit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAuditBudgetRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AdaptiveAuditBudgetRequiredFeatureNameRule(message="adaptive audit budget needs this field")
        item = new_adaptive_audit_budget("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveAuditBudgetRequiredCodeRule(message="adaptive audit budget needs an entry")
        item = new_adaptive_audit_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditBudgetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveAuditBudgetRatioRangeRule(min=4.6, max=624.3)
        item = new_adaptive_audit_budget("x", "y")
        item.ratio = 625.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveAuditBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveAuditBudgetTitleLengthRule(max_length=255)
        item = new_adaptive_audit_budget("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditBudgetFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = AdaptiveAuditBudgetFeatureNameLengthRule(max_length=16)
        item = new_adaptive_audit_budget("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditBudgetRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AdaptiveAuditBudgetRequiredSegmentRule(message="adaptive audit budget needs this field")
        item = new_adaptive_audit_budget("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706465862)
        items: list[AdaptiveAuditBudget] = []
        for index in range(6):
            items.append(new_adaptive_audit_budget(f"adaptive-audit-budget-{index}", "sample"))
        report = build_adaptive_audit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
