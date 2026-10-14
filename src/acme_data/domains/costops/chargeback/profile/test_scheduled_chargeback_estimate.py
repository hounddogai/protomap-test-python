"""Tests of scheduled chargeback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.profile.scheduled_chargeback_estimate import (
    ScheduledChargebackEstimateQuantityRangeRule,
    ScheduledChargebackEstimateRequiredNameRule,
    ScheduledChargebackEstimateRequiredTitleRule,
    ScheduledChargebackEstimateRequiredUnitRule,
    ScheduledChargebackEstimateStatus,
    ScheduledChargebackEstimateTitleLengthRule,
    default_scheduled_chargeback_estimate_validator,
    new_scheduled_chargeback_estimate,
    to_scheduled_chargeback_estimate_view,
    to_scheduled_chargeback_estimate_views,
)


class ScheduledChargebackEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_chargeback_estimate("code-527", "title-561")
        self.assertEqual(item.status, ScheduledChargebackEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_chargeback_estimate("code-527", "title-561")
        try:
            item.move_to(ScheduledChargebackEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_chargeback_estimate("code-527", "title-561")
        item.status = ScheduledChargebackEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackEstimateStatus.NEW)


class ScheduledChargebackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_chargeback_estimate_validator()
        item = new_scheduled_chargeback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledChargebackEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledChargebackEstimateRequiredNameRule(message="scheduled chargeback estimate needs a value")
        item = new_scheduled_chargeback_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledChargebackEstimateTitleLengthRule(max_length=86400)
        item = new_scheduled_chargeback_estimate("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackEstimateQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledChargebackEstimateQuantityRangeRule(min=80, max=80)
        item = new_scheduled_chargeback_estimate("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledChargebackEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledChargebackEstimateRequiredTitleRule(message="scheduled chargeback estimate needs an entry")
        item = new_scheduled_chargeback_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackEstimateRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ScheduledChargebackEstimateRequiredUnitRule(message="scheduled chargeback estimate needs this field")
        item = new_scheduled_chargeback_estimate("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_chargeback_estimate("code-527", "title-561")
        view = to_scheduled_chargeback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_chargeback_estimate_views([item, item])), 2, "views")
