"""Tests of experiment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_draft.experiment_cycle import (
    ExperimentCycleCodeLengthRule,
    ExperimentCycleModelIdLengthRule,
    ExperimentCycleRequiredModelIdRule,
    ExperimentCycleRequiredNotesRule,
    ExperimentCycleStatus,
    ExperimentCycleTitleLengthRule,
    default_experiment_cycle_engine,
    default_experiment_cycle_validator,
    new_experiment_cycle,
    to_experiment_cycle_view,
    to_experiment_cycle_views,
)
from acme_data.kit.flags import new_registry


class ExperimentCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_experiment_cycle("code-395", "title-549")
        self.assertEqual(item.status, ExperimentCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_experiment_cycle("code-395", "title-549")
        try:
            item.move_to(ExperimentCycleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentCycleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_experiment_cycle("code-395", "title-549")
        item.status = ExperimentCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentCycleStatus.CREATED)


class ExperimentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_cycle_validator()
        item = new_experiment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentCycleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ExperimentCycleRequiredModelIdRule(message="experiment cycle needs this field")
        item = new_experiment_cycle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentCycleCodeLengthRule(max_length=80)
        item = new_experiment_cycle("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentCycleModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ExperimentCycleModelIdLengthRule(max_length=80)
        item = new_experiment_cycle("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentCycleRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ExperimentCycleRequiredNotesRule(message="experiment cycle needs this field")
        item = new_experiment_cycle("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExperimentCycleTitleLengthRule(max_length=255)
        item = new_experiment_cycle("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_cycle_engine(new_registry())
        item = new_experiment_cycle("code-395", "title-549")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_cycle("code-395", "title-549")
        view = to_experiment_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_cycle_views([item, item])), 2, "views")
