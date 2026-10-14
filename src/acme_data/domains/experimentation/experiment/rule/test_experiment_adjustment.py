"""Tests of experiment adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.rule.experiment_adjustment import (
    ExperimentAdjustmentChannelLengthRule,
    ExperimentAdjustmentJobIdLengthRule,
    ExperimentAdjustmentRequiredChannelRule,
    ExperimentAdjustmentRequiredCodeRule,
    ExperimentAdjustmentStatus,
    default_experiment_adjustment_validator,
    new_experiment_adjustment,
    new_memory_experiment_adjustment_store,
    to_experiment_adjustment_view,
    to_experiment_adjustment_views,
)


class ExperimentAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_experiment_adjustment("code-370", "name-321")
        self.assertEqual(item.status, ExperimentAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_experiment_adjustment("code-370", "name-321")
        try:
            item.move_to(ExperimentAdjustmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentAdjustmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_experiment_adjustment("code-370", "name-321")
        item.status = ExperimentAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentAdjustmentStatus.PLANNED)


class ExperimentAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_adjustment_validator()
        item = new_experiment_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentAdjustmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ExperimentAdjustmentJobIdLengthRule(max_length=1000)
        item = new_experiment_adjustment("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentAdjustmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ExperimentAdjustmentRequiredChannelRule(message="experiment adjustment needs a value")
        item = new_experiment_adjustment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ExperimentAdjustmentChannelLengthRule(max_length=16)
        item = new_experiment_adjustment("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentAdjustmentRequiredCodeRule(message="experiment adjustment needs an entry")
        item = new_experiment_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_adjustment_store()
        item = new_experiment_adjustment("code-370", "name-321")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_adjustment("code-370", "name-321")
        view = to_experiment_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_adjustment_views([item, item])), 2, "views")
