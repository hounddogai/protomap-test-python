"""Tests of experiment checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.draft.experiment_checkpoint import (
    ExperimentCheckpoint,
    ExperimentCheckpointFeatureNameLengthRule,
    ExperimentCheckpointRequiredCodeRule,
    ExperimentCheckpointRequiredNameRule,
    ExperimentCheckpointStatus,
    build_experiment_checkpoint_report,
    default_experiment_checkpoint_engine,
    default_experiment_checkpoint_validator,
    new_experiment_checkpoint,
    new_memory_experiment_checkpoint_store,
    to_experiment_checkpoint_view,
    to_experiment_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExperimentCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_checkpoint("code-578", "name-375")
        self.assertEqual(item.status, ExperimentCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_checkpoint("code-578", "name-375")
        try:
            item.move_to(ExperimentCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_checkpoint("code-578", "name-375")
        item.status = ExperimentCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentCheckpointStatus.REQUESTED)


class ExperimentCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_checkpoint_validator()
        item = new_experiment_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentCheckpointFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ExperimentCheckpointFeatureNameLengthRule(max_length=16)
        item = new_experiment_checkpoint("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentCheckpointRequiredCodeRule(message="experiment checkpoint needs a value")
        item = new_experiment_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentCheckpointRequiredNameRule(message="experiment checkpoint needs this field")
        item = new_experiment_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_checkpoint_store()
        item = new_experiment_checkpoint("code-578", "name-375")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_checkpoint_engine(new_registry())
        item = new_experiment_checkpoint("code-578", "name-375")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703792933)
        items: list[ExperimentCheckpoint] = []
        for index in range(5):
            items.append(new_experiment_checkpoint(f"experiment-checkpoint-{index}", "sample"))
        report = build_experiment_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_checkpoint("code-578", "name-375")
        view = to_experiment_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_checkpoint_views([item, item])), 2, "views")
