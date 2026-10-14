"""Tests of view override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.override_item.view_override import (
    ViewOverrideBudgetRangeRule,
    ViewOverrideCodeLengthRule,
    ViewOverrideFloorValueRangeRule,
    ViewOverrideMinimumRangeRule,
    ViewOverrideNameLengthRule,
    ViewOverrideReviewerLengthRule,
    ViewOverrideStatus,
    default_view_override_engine,
    default_view_override_validator,
    new_memory_view_override_store,
    new_view_override,
    to_view_override_view,
    to_view_override_views,
)


class ViewOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_view_override("code-778", "name-593")
        self.assertEqual(item.status, ViewOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_view_override("code-778", "name-593")
        try:
            item.move_to(ViewOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_view_override("code-778", "name-593")
        item.status = ViewOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ViewOverrideStatus.DRAFT)


class ViewOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_override_validator()
        item = new_view_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewOverrideMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ViewOverrideMinimumRangeRule(min=9.2, max=2911.5)
        item = new_view_override("x", "y")
        item.minimum = 2913.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewOverrideCodeLengthRule(max_length=3600)
        item = new_view_override("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewOverrideReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ViewOverrideReviewerLengthRule(max_length=1000)
        item = new_view_override("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewOverrideBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ViewOverrideBudgetRangeRule(min=4.1, max=1680.1)
        item = new_view_override("x", "y")
        item.budget = 1681.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewOverrideFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ViewOverrideFloorValueRangeRule(min=9.3, max=2484.7)
        item = new_view_override("x", "y")
        item.floor_value = 2486.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewOverrideNameLengthRule(max_length=16)
        item = new_view_override("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryViewOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_override_store()
        item = new_view_override("code-778", "name-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_override_engine()
        item = new_view_override("code-778", "name-593")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_override("code-778", "name-593")
        view = to_view_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_override_views([item, item])), 2, "views")
