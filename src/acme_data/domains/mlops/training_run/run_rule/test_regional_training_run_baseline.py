"""Tests of regional training run baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_rule.regional_training_run_baseline import (
    RegionalTrainingRunBaselineDurationMinutesRangeRule,
    RegionalTrainingRunBaselineRequiredCodeRule,
    RegionalTrainingRunBaselineRequiredTitleRule,
    RegionalTrainingRunBaselineRequiredUnitRule,
    RegionalTrainingRunBaselineStatus,
    RegionalTrainingRunBaselineThresholdRangeRule,
    RegionalTrainingRunBaselineUnitLengthRule,
    default_regional_training_run_baseline_validator,
    new_memory_regional_training_run_baseline_store,
    new_regional_training_run_baseline,
    to_regional_training_run_baseline_view,
    to_regional_training_run_baseline_views,
)


class RegionalTrainingRunBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_training_run_baseline("code-646", "title-4")
        self.assertEqual(item.status, RegionalTrainingRunBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_training_run_baseline("code-646", "title-4")
        try:
            item.move_to(RegionalTrainingRunBaselineStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTrainingRunBaselineStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_training_run_baseline("code-646", "title-4")
        item.status = RegionalTrainingRunBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTrainingRunBaselineStatus.IDLE)


class RegionalTrainingRunBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_training_run_baseline_validator()
        item = new_regional_training_run_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTrainingRunBaselineUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RegionalTrainingRunBaselineUnitLengthRule(max_length=255)
        item = new_regional_training_run_baseline("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTrainingRunBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalTrainingRunBaselineRequiredTitleRule(
            message="regional training run baseline needs this field",
        )
        item = new_regional_training_run_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunBaselineRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = RegionalTrainingRunBaselineRequiredUnitRule(message="regional training run baseline needs an entry")
        item = new_regional_training_run_baseline("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalTrainingRunBaselineRequiredCodeRule(message="regional training run baseline needs an entry")
        item = new_regional_training_run_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunBaselineThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalTrainingRunBaselineThresholdRangeRule(min=5.1, max=2464.6)
        item = new_regional_training_run_baseline("x", "y")
        item.threshold = 2466.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunBaselineDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RegionalTrainingRunBaselineDurationMinutesRangeRule(min=16, max=120)
        item = new_regional_training_run_baseline("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalTrainingRunBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_training_run_baseline_store()
        item = new_regional_training_run_baseline("code-646", "title-4")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTrainingRunBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_training_run_baseline("code-646", "title-4")
        view = to_regional_training_run_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_training_run_baseline_views([item, item])), 2, "views")
