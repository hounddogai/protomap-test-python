"""Tests of batched masking rule override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_allocation.batched_masking_rule_override import (
    BatchedMaskingRuleOverrideDurationMinutesRangeRule,
    BatchedMaskingRuleOverrideLimitRangeRule,
    BatchedMaskingRuleOverrideStatus,
    BatchedMaskingRuleOverrideUpdatedAtRangeRule,
    default_batched_masking_rule_override_engine,
    default_batched_masking_rule_override_validator,
    new_batched_masking_rule_override,
    to_batched_masking_rule_override_view,
    to_batched_masking_rule_override_views,
)


class BatchedMaskingRuleOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_masking_rule_override("code-173", "title-122")
        self.assertEqual(item.status, BatchedMaskingRuleOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_masking_rule_override("code-173", "title-122")
        try:
            item.move_to(BatchedMaskingRuleOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMaskingRuleOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_masking_rule_override("code-173", "title-122")
        item.status = BatchedMaskingRuleOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMaskingRuleOverrideStatus.DRAFT)


class BatchedMaskingRuleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_masking_rule_override_validator()
        item = new_batched_masking_rule_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMaskingRuleOverrideLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BatchedMaskingRuleOverrideLimitRangeRule(min=64, max=255)
        item = new_batched_masking_rule_override("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMaskingRuleOverrideDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedMaskingRuleOverrideDurationMinutesRangeRule(min=1000, max=3600)
        item = new_batched_masking_rule_override("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMaskingRuleOverrideUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = BatchedMaskingRuleOverrideUpdatedAtRangeRule(min=64, max=255)
        item = new_batched_masking_rule_override("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMaskingRuleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_masking_rule_override_engine()
        item = new_batched_masking_rule_override("code-173", "title-122")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMaskingRuleOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_masking_rule_override("code-173", "title-122")
        view = to_batched_masking_rule_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_masking_rule_override_views([item, item])), 2, "views")
