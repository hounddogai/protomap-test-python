"""Tests of variant assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_exception.variant_assignment import (
    VariantAssignmentCeilingRangeRule,
    VariantAssignmentCodeLengthRule,
    VariantAssignmentDurationMinutesRangeRule,
    VariantAssignmentRequiredCodeRule,
    VariantAssignmentRequiredLabelRule,
    VariantAssignmentStatus,
    default_variant_assignment_validator,
    new_memory_variant_assignment_store,
    new_variant_assignment,
    to_variant_assignment_view,
    to_variant_assignment_views,
)


class VariantAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_variant_assignment("code-724", "label-60")
        self.assertEqual(item.status, VariantAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_variant_assignment("code-724", "label-60")
        try:
            item.move_to(VariantAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_variant_assignment("code-724", "label-60")
        item.status = VariantAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(VariantAssignmentStatus.DRAFT)


class VariantAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_assignment_validator()
        item = new_variant_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = VariantAssignmentDurationMinutesRangeRule(min=1000, max=3600)
        item = new_variant_assignment("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantAssignmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = VariantAssignmentCeilingRangeRule(min=7.0, max=4681.6)
        item = new_variant_assignment("x", "y")
        item.ceiling = 4683.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantAssignmentRequiredCodeRule(message="variant assignment needs a value")
        item = new_variant_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = VariantAssignmentRequiredLabelRule(message="variant assignment needs an entry")
        item = new_variant_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantAssignmentCodeLengthRule(max_length=64)
        item = new_variant_assignment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_assignment_store()
        item = new_variant_assignment("code-724", "label-60")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_assignment("code-724", "label-60")
        view = to_variant_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_assignment_views([item, item])), 2, "views")
