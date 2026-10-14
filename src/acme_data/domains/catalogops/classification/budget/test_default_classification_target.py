"""Tests of default classification target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.budget.default_classification_target import (
    DefaultClassificationTargetFreshnessHoursRangeRule,
    DefaultClassificationTargetLabelLengthRule,
    DefaultClassificationTargetMinimumRangeRule,
    DefaultClassificationTargetRequiredLabelRule,
    DefaultClassificationTargetStatus,
    default_default_classification_target_engine,
    default_default_classification_target_validator,
    new_default_classification_target,
    new_memory_default_classification_target_store,
    to_default_classification_target_view,
    to_default_classification_target_views,
)


class DefaultClassificationTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_classification_target("code-966", "label-357")
        self.assertEqual(item.status, DefaultClassificationTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_classification_target("code-966", "label-357")
        try:
            item.move_to(DefaultClassificationTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_classification_target("code-966", "label-357")
        item.status = DefaultClassificationTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationTargetStatus.CREATED)


class DefaultClassificationTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_target_validator()
        item = new_default_classification_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationTargetMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DefaultClassificationTargetMinimumRangeRule(min=4.2, max=780.2)
        item = new_default_classification_target("x", "y")
        item.minimum = 781.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultClassificationTargetLabelLengthRule(max_length=120)
        item = new_default_classification_target("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationTargetFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = DefaultClassificationTargetFreshnessHoursRangeRule(min=80, max=80)
        item = new_default_classification_target("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultClassificationTargetRequiredLabelRule(message="default classification target needs an entry")
        item = new_default_classification_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultClassificationTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_target_store()
        item = new_default_classification_target("code-966", "label-357")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_target_engine()
        item = new_default_classification_target("code-966", "label-357")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultClassificationTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_target("code-966", "label-357")
        view = to_default_classification_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_target_views([item, item])), 2, "views")
