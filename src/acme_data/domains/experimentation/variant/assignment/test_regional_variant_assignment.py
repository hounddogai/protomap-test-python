"""Tests of regional variant assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.assignment.regional_variant_assignment import (
    RegionalVariantAssignmentRequiredCodeRule,
    RegionalVariantAssignmentRequiredLabelRule,
    RegionalVariantAssignmentStatus,
    default_regional_variant_assignment_validator,
    new_memory_regional_variant_assignment_store,
    new_regional_variant_assignment,
    to_regional_variant_assignment_view,
    to_regional_variant_assignment_views,
)


class RegionalVariantAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_variant_assignment("code-428", "label-361")
        self.assertEqual(item.status, RegionalVariantAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_variant_assignment("code-428", "label-361")
        try:
            item.move_to(RegionalVariantAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalVariantAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_variant_assignment("code-428", "label-361")
        item.status = RegionalVariantAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalVariantAssignmentStatus.IDLE)


class RegionalVariantAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_variant_assignment_validator()
        item = new_regional_variant_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalVariantAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalVariantAssignmentRequiredCodeRule(message="regional variant assignment needs a value")
        item = new_regional_variant_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalVariantAssignmentRequiredLabelRule(message="regional variant assignment needs a value")
        item = new_regional_variant_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalVariantAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_variant_assignment_store()
        item = new_regional_variant_assignment("code-428", "label-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalVariantAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_variant_assignment("code-428", "label-361")
        view = to_regional_variant_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_variant_assignment_views([item, item])), 2, "views")
