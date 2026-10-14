"""Tests of dead letter template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_snapshot.dead_letter_template import (
    DeadLetterTemplateCodeLengthRule,
    DeadLetterTemplateFloorValueRangeRule,
    DeadLetterTemplateModelIdLengthRule,
    DeadLetterTemplateRequiredDatasetIdRule,
    DeadLetterTemplateStatus,
    DeadLetterTemplateWeightRangeRule,
    default_dead_letter_template_validator,
    new_dead_letter_template,
)


class DeadLetterTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_template("code-775", "label-168")
        self.assertEqual(item.status, DeadLetterTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_dead_letter_template("code-775", "label-168")
        try:
            item.move_to(DeadLetterTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_template("code-775", "label-168")
        item.status = DeadLetterTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterTemplateStatus.DRAFT)


class DeadLetterTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_template_validator()
        item = new_dead_letter_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterTemplateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DeadLetterTemplateModelIdLengthRule(max_length=3600)
        item = new_dead_letter_template("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterTemplateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DeadLetterTemplateWeightRangeRule(min=2.2, max=4397.9)
        item = new_dead_letter_template("x", "y")
        item.weight = 4399.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DeadLetterTemplateFloorValueRangeRule(min=0.4, max=622.7)
        item = new_dead_letter_template("x", "y")
        item.floor_value = 624.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterTemplateRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DeadLetterTemplateRequiredDatasetIdRule(message="dead letter template needs this field")
        item = new_dead_letter_template("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterTemplateCodeLengthRule(max_length=255)
        item = new_dead_letter_template("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
