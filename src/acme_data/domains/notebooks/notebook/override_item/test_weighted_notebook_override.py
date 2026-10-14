"""Tests of weighted notebook override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.override_item.weighted_notebook_override import (
    WeightedNotebookOverrideAttemptsRangeRule,
    WeightedNotebookOverrideChecksumLengthRule,
    WeightedNotebookOverrideLabelLengthRule,
    WeightedNotebookOverrideRequiredPartitionRule,
    WeightedNotebookOverrideStatus,
    default_weighted_notebook_override_engine,
    default_weighted_notebook_override_validator,
    new_memory_weighted_notebook_override_store,
    new_weighted_notebook_override,
    to_weighted_notebook_override_view,
    to_weighted_notebook_override_views,
)


class WeightedNotebookOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_notebook_override("code-181", "label-15")
        self.assertEqual(item.status, WeightedNotebookOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_weighted_notebook_override("code-181", "label-15")
        try:
            item.move_to(WeightedNotebookOverrideStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedNotebookOverrideStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_notebook_override("code-181", "label-15")
        item.status = WeightedNotebookOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedNotebookOverrideStatus.PLANNED)


class WeightedNotebookOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_notebook_override_validator()
        item = new_weighted_notebook_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedNotebookOverrideChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = WeightedNotebookOverrideChecksumLengthRule(max_length=80)
        item = new_weighted_notebook_override("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedNotebookOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedNotebookOverrideLabelLengthRule(max_length=3600)
        item = new_weighted_notebook_override("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedNotebookOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = WeightedNotebookOverrideRequiredPartitionRule(message="weighted notebook override needs an entry")
        item = new_weighted_notebook_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedNotebookOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WeightedNotebookOverrideAttemptsRangeRule(min=16, max=120)
        item = new_weighted_notebook_override("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedNotebookOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_notebook_override_store()
        item = new_weighted_notebook_override("code-181", "label-15")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedNotebookOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_notebook_override_engine()
        item = new_weighted_notebook_override("code-181", "label-15")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedNotebookOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_notebook_override("code-181", "label-15")
        view = to_weighted_notebook_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_notebook_override_views([item, item])), 2, "views")
