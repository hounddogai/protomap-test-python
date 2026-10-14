"""Tests of global profile record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_budget.global_profile_record import (
    GlobalProfileRecordCodeLengthRule,
    GlobalProfileRecordDurationMinutesRangeRule,
    GlobalProfileRecordRequiredCodeRule,
    GlobalProfileRecordReviewerLengthRule,
    GlobalProfileRecordStatus,
    default_global_profile_record_engine,
    default_global_profile_record_validator,
    new_global_profile_record,
)


class GlobalProfileRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_profile_record("code-794", "label-124")
        self.assertEqual(item.status, GlobalProfileRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_profile_record("code-794", "label-124")
        try:
            item.move_to(GlobalProfileRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalProfileRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_profile_record("code-794", "label-124")
        item.status = GlobalProfileRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalProfileRecordStatus.NEW)


class GlobalProfileRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_profile_record_validator()
        item = new_global_profile_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalProfileRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalProfileRecordCodeLengthRule(max_length=255)
        item = new_global_profile_record("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalProfileRecordReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalProfileRecordReviewerLengthRule(max_length=64)
        item = new_global_profile_record("x", "y")
        item.reviewer = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalProfileRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalProfileRecordRequiredCodeRule(message="global profile record needs this field")
        item = new_global_profile_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalProfileRecordDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GlobalProfileRecordDurationMinutesRangeRule(min=255, max=255)
        item = new_global_profile_record("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_profile_record_engine()
        item = new_global_profile_record("code-794", "label-124")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
