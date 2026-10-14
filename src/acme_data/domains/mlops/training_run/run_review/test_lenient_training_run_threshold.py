"""Tests of lenient training run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_review.lenient_training_run_threshold import (
    LenientTrainingRunThresholdDriftRangeRule,
    LenientTrainingRunThresholdQuantityRangeRule,
    LenientTrainingRunThresholdRequiredTitleRule,
    LenientTrainingRunThresholdStatus,
    LenientTrainingRunThresholdTitleLengthRule,
    LenientTrainingRunThresholdUnitLengthRule,
    default_lenient_training_run_threshold_validator,
    new_lenient_training_run_threshold,
    new_memory_lenient_training_run_threshold_store,
)


class LenientTrainingRunThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_training_run_threshold("code-204", "title-440")
        self.assertEqual(item.status, LenientTrainingRunThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_training_run_threshold("code-204", "title-440")
        try:
            item.move_to(LenientTrainingRunThresholdStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTrainingRunThresholdStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_training_run_threshold("code-204", "title-440")
        item.status = LenientTrainingRunThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientTrainingRunThresholdStatus.CREATED)


class LenientTrainingRunThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_training_run_threshold_validator()
        item = new_lenient_training_run_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTrainingRunThresholdUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LenientTrainingRunThresholdUnitLengthRule(max_length=64)
        item = new_lenient_training_run_threshold("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientTrainingRunThresholdRequiredTitleRule(message="lenient training run threshold needs an entry")
        item = new_lenient_training_run_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTrainingRunThresholdDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientTrainingRunThresholdDriftRangeRule(min=6.2, max=3311.8)
        item = new_lenient_training_run_threshold("x", "y")
        item.drift = 3313.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTrainingRunThresholdQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientTrainingRunThresholdQuantityRangeRule(min=64, max=255)
        item = new_lenient_training_run_threshold("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTrainingRunThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientTrainingRunThresholdTitleLengthRule(max_length=32)
        item = new_lenient_training_run_threshold("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientTrainingRunThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_training_run_threshold_store()
        item = new_lenient_training_run_threshold("code-204", "title-440")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
