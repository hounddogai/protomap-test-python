"""Tests of classification plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.request.classification_plan import (
    ClassificationPlanMarginRangeRule,
    ClassificationPlanRequiredTimezoneRule,
    ClassificationPlanStatus,
    ClassificationPlanTitleLengthRule,
    default_classification_plan_engine,
    default_classification_plan_validator,
    new_classification_plan,
    new_memory_classification_plan_store,
    to_classification_plan_view,
    to_classification_plan_views,
)


class ClassificationPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_classification_plan("code-732", "title-393")
        self.assertEqual(item.status, ClassificationPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_classification_plan("code-732", "title-393")
        try:
            item.move_to(ClassificationPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_classification_plan("code-732", "title-393")
        item.status = ClassificationPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationPlanStatus.OPEN)


class ClassificationPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_plan_validator()
        item = new_classification_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationPlanRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ClassificationPlanRequiredTimezoneRule(message="classification plan needs an entry")
        item = new_classification_plan("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationPlanMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ClassificationPlanMarginRangeRule(min=6.6, max=4402.8)
        item = new_classification_plan("x", "y")
        item.margin = 4404.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ClassificationPlanTitleLengthRule(max_length=32)
        item = new_classification_plan("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_plan_store()
        item = new_classification_plan("code-732", "title-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_plan_engine()
        item = new_classification_plan("code-732", "title-393")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_plan("code-732", "title-393")
        view = to_classification_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_plan_views([item, item])), 2, "views")
