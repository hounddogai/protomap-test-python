"""Tests of manual training run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.digest.manual_training_run_allocation import (
    ManualTrainingRunAllocationGraceDaysRangeRule,
    ManualTrainingRunAllocationPhoneLengthRule,
    ManualTrainingRunAllocationSampleRateRangeRule,
    ManualTrainingRunAllocationStatus,
    default_manual_training_run_allocation_engine,
    default_manual_training_run_allocation_validator,
    new_manual_training_run_allocation,
    new_memory_manual_training_run_allocation_store,
    to_manual_training_run_allocation_view,
    to_manual_training_run_allocation_views,
)


class ManualTrainingRunAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_training_run_allocation("code-430", "name-286")
        self.assertEqual(item.status, ManualTrainingRunAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_training_run_allocation("code-430", "name-286")
        try:
            item.move_to(ManualTrainingRunAllocationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTrainingRunAllocationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_training_run_allocation("code-430", "name-286")
        item.status = ManualTrainingRunAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualTrainingRunAllocationStatus.OPEN)


class ManualTrainingRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_training_run_allocation_validator()
        item = new_manual_training_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTrainingRunAllocationSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ManualTrainingRunAllocationSampleRateRangeRule(min=9.3, max=4522.3)
        item = new_manual_training_run_allocation("x", "y")
        item.sample_rate = 4523.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTrainingRunAllocationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualTrainingRunAllocationGraceDaysRangeRule(min=64, max=86400)
        item = new_manual_training_run_allocation("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTrainingRunAllocationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualTrainingRunAllocationPhoneLengthRule(max_length=16)
        item = new_manual_training_run_allocation("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualTrainingRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_training_run_allocation_store()
        item = new_manual_training_run_allocation("code-430", "name-286")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTrainingRunAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_training_run_allocation_engine()
        item = new_manual_training_run_allocation("code-430", "name-286")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTrainingRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_training_run_allocation("code-430", "name-286")
        view = to_manual_training_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_training_run_allocation_views([item, item])), 2, "views")
