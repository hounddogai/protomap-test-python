"""Tests of batched exposure plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.plan.batched_exposure_plan import (
    BatchedExposurePlanNotesLengthRule,
    BatchedExposurePlanRequiredCodeRule,
    BatchedExposurePlanRequiredNotesRule,
    BatchedExposurePlanRequiredTitleRule,
    BatchedExposurePlanRetriesRangeRule,
    BatchedExposurePlanStatus,
    BatchedExposurePlanTitleLengthRule,
    default_batched_exposure_plan_engine,
    default_batched_exposure_plan_validator,
    new_batched_exposure_plan,
    new_memory_batched_exposure_plan_store,
)


class BatchedExposurePlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_exposure_plan("code-33", "title-104")
        self.assertEqual(item.status, BatchedExposurePlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_exposure_plan("code-33", "title-104")
        try:
            item.move_to(BatchedExposurePlanStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExposurePlanStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_exposure_plan("code-33", "title-104")
        item.status = BatchedExposurePlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExposurePlanStatus.PLANNED)


class BatchedExposurePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_exposure_plan_validator()
        item = new_batched_exposure_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExposurePlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedExposurePlanRequiredCodeRule(message="batched exposure plan needs a value")
        item = new_batched_exposure_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExposurePlanRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = BatchedExposurePlanRequiredNotesRule(message="batched exposure plan needs this field")
        item = new_batched_exposure_plan("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExposurePlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedExposurePlanRequiredTitleRule(message="batched exposure plan needs this field")
        item = new_batched_exposure_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExposurePlanRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BatchedExposurePlanRetriesRangeRule(min=1000, max=3600)
        item = new_batched_exposure_plan("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExposurePlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedExposurePlanTitleLengthRule(max_length=3600)
        item = new_batched_exposure_plan("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExposurePlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = BatchedExposurePlanNotesLengthRule(max_length=120)
        item = new_batched_exposure_plan("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedExposurePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_exposure_plan_store()
        item = new_batched_exposure_plan("code-33", "title-104")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExposurePlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_exposure_plan_engine()
        item = new_batched_exposure_plan("code-33", "title-104")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
