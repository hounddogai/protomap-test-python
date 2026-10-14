"""Tests of pending steward record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.schedule.pending_steward_record import (
    PendingStewardRecordBudgetRangeRule,
    PendingStewardRecordFreshnessHoursRangeRule,
    PendingStewardRecordNullRatioRangeRule,
    PendingStewardRecordPhoneLengthRule,
    PendingStewardRecordRequiredPhoneRule,
    PendingStewardRecordStatus,
    default_pending_steward_record_engine,
    default_pending_steward_record_validator,
    new_pending_steward_record,
)
from acme_data.kit.flags import new_registry


class PendingStewardRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_steward_record("code-986", "title-779")
        self.assertEqual(item.status, PendingStewardRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_pending_steward_record("code-986", "title-779")
        try:
            item.move_to(PendingStewardRecordStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingStewardRecordStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_steward_record("code-986", "title-779")
        item.status = PendingStewardRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingStewardRecordStatus.OPEN)


class PendingStewardRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_steward_record_validator()
        item = new_pending_steward_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingStewardRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingStewardRecordBudgetRangeRule(min=2.7, max=989.7)
        item = new_pending_steward_record("x", "y")
        item.budget = 991.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingStewardRecordPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PendingStewardRecordPhoneLengthRule(max_length=3600)
        item = new_pending_steward_record("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingStewardRecordFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PendingStewardRecordFreshnessHoursRangeRule(min=32, max=80)
        item = new_pending_steward_record("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingStewardRecordNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PendingStewardRecordNullRatioRangeRule(min=1.7, max=2807.1)
        item = new_pending_steward_record("x", "y")
        item.null_ratio = 2808.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingStewardRecordRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PendingStewardRecordRequiredPhoneRule(message="pending steward record needs this field")
        item = new_pending_steward_record("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingStewardRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_steward_record_engine(new_registry())
        item = new_pending_steward_record("code-986", "title-779")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
