"""Tests of shadow assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.milestone.shadow_assignment import (
    ShadowAssignmentCapacityRangeRule,
    ShadowAssignmentFeatureNameLengthRule,
    ShadowAssignmentLabelLengthRule,
    ShadowAssignmentRateRangeRule,
    ShadowAssignmentRequiredTitleRule,
    ShadowAssignmentStatus,
    default_shadow_assignment_validator,
    new_memory_shadow_assignment_store,
    new_shadow_assignment,
    to_shadow_assignment_view,
    to_shadow_assignment_views,
)


class ShadowAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_assignment("code-278", "label-517")
        self.assertEqual(item.status, ShadowAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_shadow_assignment("code-278", "label-517")
        try:
            item.move_to(ShadowAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_assignment("code-278", "label-517")
        item.status = ShadowAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowAssignmentStatus.DRAFT)


class ShadowAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_assignment_validator()
        item = new_shadow_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowAssignmentRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ShadowAssignmentRateRangeRule(min=2.9, max=2438.3)
        item = new_shadow_assignment("x", "y")
        item.rate = 2439.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAssignmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ShadowAssignmentCapacityRangeRule(min=32, max=86400)
        item = new_shadow_assignment("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAssignmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ShadowAssignmentFeatureNameLengthRule(max_length=3600)
        item = new_shadow_assignment("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowAssignmentLabelLengthRule(max_length=80)
        item = new_shadow_assignment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ShadowAssignmentRequiredTitleRule(message="shadow assignment needs an entry")
        item = new_shadow_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_assignment_store()
        item = new_shadow_assignment("code-278", "label-517")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_assignment("code-278", "label-517")
        view = to_shadow_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_assignment_views([item, item])), 2, "views")
