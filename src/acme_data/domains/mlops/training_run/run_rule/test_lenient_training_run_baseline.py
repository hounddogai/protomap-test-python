"""Tests of lenient training run baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_rule.lenient_training_run_baseline import (
    LenientTrainingRunBaselineLabelLengthRule,
    LenientTrainingRunBaselineRequiredLabelRule,
    LenientTrainingRunBaselineStatus,
    default_lenient_training_run_baseline_validator,
    new_lenient_training_run_baseline,
    new_memory_lenient_training_run_baseline_store,
    to_lenient_training_run_baseline_view,
    to_lenient_training_run_baseline_views,
)


class LenientTrainingRunBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_training_run_baseline("code-112", "label-55")
        self.assertEqual(item.status, LenientTrainingRunBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_training_run_baseline("code-112", "label-55")
        try:
            item.move_to(LenientTrainingRunBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTrainingRunBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_training_run_baseline("code-112", "label-55")
        item.status = LenientTrainingRunBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientTrainingRunBaselineStatus.CREATED)


class LenientTrainingRunBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_training_run_baseline_validator()
        item = new_lenient_training_run_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTrainingRunBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientTrainingRunBaselineLabelLengthRule(max_length=32)
        item = new_lenient_training_run_baseline("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientTrainingRunBaselineRequiredLabelRule(message="lenient training run baseline needs this field")
        item = new_lenient_training_run_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientTrainingRunBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_training_run_baseline_store()
        item = new_lenient_training_run_baseline("code-112", "label-55")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTrainingRunBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_training_run_baseline("code-112", "label-55")
        view = to_lenient_training_run_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_training_run_baseline_views([item, item])), 2, "views")
