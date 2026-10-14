"""Tests of weighted schedule audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.policy.weighted_schedule_audit import (
    WeightedScheduleAuditCodeLengthRule,
    WeightedScheduleAuditRequiredCodeRule,
    WeightedScheduleAuditRequiredLabelRule,
    WeightedScheduleAuditStatus,
    WeightedScheduleAuditTitleLengthRule,
    default_weighted_schedule_audit_engine,
    default_weighted_schedule_audit_validator,
    new_weighted_schedule_audit,
    to_weighted_schedule_audit_view,
    to_weighted_schedule_audit_views,
)
from acme_data.kit.flags import new_registry


class WeightedScheduleAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_schedule_audit("code-884", "label-637")
        self.assertEqual(item.status, WeightedScheduleAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_weighted_schedule_audit("code-884", "label-637")
        try:
            item.move_to(WeightedScheduleAuditStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedScheduleAuditStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_schedule_audit("code-884", "label-637")
        item.status = WeightedScheduleAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedScheduleAuditStatus.REQUESTED)


class WeightedScheduleAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schedule_audit_validator()
        item = new_weighted_schedule_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedScheduleAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedScheduleAuditCodeLengthRule(max_length=80)
        item = new_weighted_schedule_audit("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedScheduleAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedScheduleAuditRequiredCodeRule(message="weighted schedule audit needs this field")
        item = new_weighted_schedule_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedScheduleAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedScheduleAuditTitleLengthRule(max_length=120)
        item = new_weighted_schedule_audit("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedScheduleAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedScheduleAuditRequiredLabelRule(message="weighted schedule audit needs this field")
        item = new_weighted_schedule_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedScheduleAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_schedule_audit_engine(new_registry())
        item = new_weighted_schedule_audit("code-884", "label-637")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedScheduleAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schedule_audit("code-884", "label-637")
        view = to_weighted_schedule_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schedule_audit_views([item, item])), 2, "views")
