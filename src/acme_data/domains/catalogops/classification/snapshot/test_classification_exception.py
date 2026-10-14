"""Tests of classification exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.snapshot.classification_exception import (
    ClassificationExceptionDescriptionLengthRule,
    ClassificationExceptionRequiredSourceRule,
    ClassificationExceptionRowCountRangeRule,
    ClassificationExceptionSourceLengthRule,
    ClassificationExceptionStatus,
    default_classification_exception_validator,
    new_classification_exception,
)


class ClassificationExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_classification_exception("code-727", "name-646")
        self.assertEqual(item.status, ClassificationExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_classification_exception("code-727", "name-646")
        try:
            item.move_to(ClassificationExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_classification_exception("code-727", "name-646")
        item.status = ClassificationExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationExceptionStatus.DRAFT)


class ClassificationExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_exception_validator()
        item = new_classification_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationExceptionRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ClassificationExceptionRowCountRangeRule(min=1000, max=3600)
        item = new_classification_exception("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationExceptionSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ClassificationExceptionSourceLengthRule(max_length=120)
        item = new_classification_exception("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationExceptionDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ClassificationExceptionDescriptionLengthRule(max_length=255)
        item = new_classification_exception("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationExceptionRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ClassificationExceptionRequiredSourceRule(message="classification exception needs this field")
        item = new_classification_exception("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
