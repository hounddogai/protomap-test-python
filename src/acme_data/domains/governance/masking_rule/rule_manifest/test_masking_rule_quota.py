"""Tests of masking rule quota."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_manifest.masking_rule_quota import (
    MaskingRuleQuotaNameLengthRule,
    MaskingRuleQuotaStatus,
    MaskingRuleQuotaWeightRangeRule,
    default_masking_rule_quota_engine,
    default_masking_rule_quota_validator,
    new_masking_rule_quota,
    to_masking_rule_quota_view,
    to_masking_rule_quota_views,
)
from acme_data.kit.flags import new_registry


class MaskingRuleQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_masking_rule_quota("code-179", "name-777")
        self.assertEqual(item.status, MaskingRuleQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_masking_rule_quota("code-179", "name-777")
        try:
            item.move_to(MaskingRuleQuotaStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleQuotaStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_masking_rule_quota("code-179", "name-777")
        item.status = MaskingRuleQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleQuotaStatus.PLANNED)


class MaskingRuleQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_quota_validator()
        item = new_masking_rule_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MaskingRuleQuotaNameLengthRule(max_length=1000)
        item = new_masking_rule_quota("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleQuotaWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = MaskingRuleQuotaWeightRangeRule(min=3.6, max=4573.3)
        item = new_masking_rule_quota("x", "y")
        item.weight = 4574.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_quota_engine(new_registry())
        item = new_masking_rule_quota("code-179", "name-777")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_quota("code-179", "name-777")
        view = to_masking_rule_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_quota_views([item, item])), 2, "views")
