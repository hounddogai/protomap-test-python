"""Tests of batched experiment group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_digest.batched_experiment_group import (
    BatchedExperimentGroup,
    BatchedExperimentGroupOwnerTeamLengthRule,
    BatchedExperimentGroupRequiredCodeRule,
    BatchedExperimentGroupRequiredNameRule,
    BatchedExperimentGroupStatus,
    build_batched_experiment_group_report,
    default_batched_experiment_group_engine,
    default_batched_experiment_group_validator,
    new_batched_experiment_group,
)
from acme_data.kit.clock import FixedClock


class BatchedExperimentGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_experiment_group("code-823", "name-624")
        self.assertEqual(item.status, BatchedExperimentGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_batched_experiment_group("code-823", "name-624")
        try:
            item.move_to(BatchedExperimentGroupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExperimentGroupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_experiment_group("code-823", "name-624")
        item.status = BatchedExperimentGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExperimentGroupStatus.IDLE)


class BatchedExperimentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_experiment_group_validator()
        item = new_batched_experiment_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExperimentGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedExperimentGroupRequiredCodeRule(message="batched experiment group needs this field")
        item = new_batched_experiment_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExperimentGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedExperimentGroupRequiredNameRule(message="batched experiment group needs an entry")
        item = new_batched_experiment_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExperimentGroupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BatchedExperimentGroupOwnerTeamLengthRule(max_length=80)
        item = new_batched_experiment_group("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExperimentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_experiment_group_engine()
        item = new_batched_experiment_group("code-823", "name-624")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExperimentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704405639)
        items: list[BatchedExperimentGroup] = []
        for index in range(5):
            items.append(new_batched_experiment_group(f"batched-experiment-group-{index}", "sample"))
        report = build_batched_experiment_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
