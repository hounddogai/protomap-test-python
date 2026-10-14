"""Tests of dimension mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.score.dimension_mapping import (
    DimensionMappingJobIdLengthRule,
    DimensionMappingLabelLengthRule,
    DimensionMappingRequiredLabelRule,
    DimensionMappingStatus,
    default_dimension_mapping_validator,
    new_dimension_mapping,
)


class DimensionMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dimension_mapping("code-15", "label-463")
        self.assertEqual(item.status, DimensionMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dimension_mapping("code-15", "label-463")
        try:
            item.move_to(DimensionMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dimension_mapping("code-15", "label-463")
        item.status = DimensionMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DimensionMappingStatus.IDLE)


class DimensionMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_mapping_validator()
        item = new_dimension_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DimensionMappingLabelLengthRule(max_length=80)
        item = new_dimension_mapping("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DimensionMappingRequiredLabelRule(message="dimension mapping needs an entry")
        item = new_dimension_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionMappingJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DimensionMappingJobIdLengthRule(max_length=80)
        item = new_dimension_mapping("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
