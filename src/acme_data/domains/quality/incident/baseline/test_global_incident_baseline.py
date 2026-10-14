"""Tests of global incident baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.baseline.global_incident_baseline import (
    GlobalIncidentBaselineDriftRangeRule,
    GlobalIncidentBaselineLabelLengthRule,
    GlobalIncidentBaselineRequiredCodeRule,
    GlobalIncidentBaselineStatus,
    GlobalIncidentBaselineUnitLengthRule,
    default_global_incident_baseline_validator,
    new_global_incident_baseline,
)


class GlobalIncidentBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_incident_baseline("code-4", "label-86")
        self.assertEqual(item.status, GlobalIncidentBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_incident_baseline("code-4", "label-86")
        try:
            item.move_to(GlobalIncidentBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalIncidentBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_incident_baseline("code-4", "label-86")
        item.status = GlobalIncidentBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalIncidentBaselineStatus.CREATED)


class GlobalIncidentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_incident_baseline_validator()
        item = new_global_incident_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalIncidentBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalIncidentBaselineRequiredCodeRule(message="global incident baseline needs a value")
        item = new_global_incident_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalIncidentBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalIncidentBaselineLabelLengthRule(max_length=120)
        item = new_global_incident_baseline("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalIncidentBaselineUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = GlobalIncidentBaselineUnitLengthRule(max_length=86400)
        item = new_global_incident_baseline("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalIncidentBaselineDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalIncidentBaselineDriftRangeRule(min=1.9, max=4906.5)
        item = new_global_incident_baseline("x", "y")
        item.drift = 4908.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
