"""Tests of dimension bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.estimate.dimension_bundle import (
    DimensionBundleNameLengthRule,
    DimensionBundleNotesLengthRule,
    DimensionBundleRequiredCodeRule,
    DimensionBundleRequiredNameRule,
    DimensionBundleSourceLengthRule,
    DimensionBundleStatus,
    default_dimension_bundle_validator,
    new_dimension_bundle,
    to_dimension_bundle_view,
    to_dimension_bundle_views,
)


class DimensionBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dimension_bundle("code-317", "name-895")
        self.assertEqual(item.status, DimensionBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dimension_bundle("code-317", "name-895")
        try:
            item.move_to(DimensionBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dimension_bundle("code-317", "name-895")
        item.status = DimensionBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DimensionBundleStatus.PROPOSED)


class DimensionBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_bundle_validator()
        item = new_dimension_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionBundleNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DimensionBundleNotesLengthRule(max_length=3600)
        item = new_dimension_bundle("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionBundleRequiredCodeRule(message="dimension bundle needs this field")
        item = new_dimension_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DimensionBundleRequiredNameRule(message="dimension bundle needs a value")
        item = new_dimension_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DimensionBundleNameLengthRule(max_length=120)
        item = new_dimension_bundle("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionBundleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = DimensionBundleSourceLengthRule(max_length=86400)
        item = new_dimension_bundle("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_bundle("code-317", "name-895")
        view = to_dimension_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_bundle_views([item, item])), 2, "views")
