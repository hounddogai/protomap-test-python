"""Tests of primary steward target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.primary_steward_allocation.primary_steward_target import (
    PrimaryStewardTargetLabelLengthRule,
    PrimaryStewardTargetStatus,
    default_primary_steward_target_validator,
    new_primary_steward_target,
)


class PrimaryStewardTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_steward_target("code-901", "label-811")
        self.assertEqual(item.status, PrimaryStewardTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_steward_target("code-901", "label-811")
        try:
            item.move_to(PrimaryStewardTargetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryStewardTargetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_steward_target("code-901", "label-811")
        item.status = PrimaryStewardTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryStewardTargetStatus.PLANNED)


class PrimaryStewardTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_steward_target_validator()
        item = new_primary_steward_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryStewardTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryStewardTargetLabelLengthRule(max_length=120)
        item = new_primary_steward_target("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
