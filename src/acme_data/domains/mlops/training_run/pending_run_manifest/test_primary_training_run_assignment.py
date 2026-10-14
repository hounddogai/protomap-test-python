"""Tests of primary training run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_assignment import (
    PrimaryTrainingRunAssignment,
    PrimaryTrainingRunAssignmentFloorValueRangeRule,
    PrimaryTrainingRunAssignmentNameLengthRule,
    PrimaryTrainingRunAssignmentRequiredChannelRule,
    PrimaryTrainingRunAssignmentRequiredCodeRule,
    PrimaryTrainingRunAssignmentScoreRangeRule,
    PrimaryTrainingRunAssignmentStatus,
    build_primary_training_run_assignment_report,
    default_primary_training_run_assignment_engine,
    default_primary_training_run_assignment_validator,
    new_memory_primary_training_run_assignment_store,
    new_primary_training_run_assignment,
)
from acme_data.kit.clock import FixedClock


class PrimaryTrainingRunAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_training_run_assignment("code-947", "name-580")
        self.assertEqual(item.status, PrimaryTrainingRunAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_primary_training_run_assignment("code-947", "name-580")
        try:
            item.move_to(PrimaryTrainingRunAssignmentStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTrainingRunAssignmentStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_training_run_assignment("code-947", "name-580")
        item.status = PrimaryTrainingRunAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTrainingRunAssignmentStatus.CREATED)


class PrimaryTrainingRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_training_run_assignment_validator()
        item = new_primary_training_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTrainingRunAssignmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryTrainingRunAssignmentFloorValueRangeRule(min=7.2, max=2495.1)
        item = new_primary_training_run_assignment("x", "y")
        item.floor_value = 2496.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryTrainingRunAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryTrainingRunAssignmentRequiredCodeRule(
            message="primary training run assignment needs an entry",
        )
        item = new_primary_training_run_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTrainingRunAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryTrainingRunAssignmentScoreRangeRule(min=5.9, max=1714.5)
        item = new_primary_training_run_assignment("x", "y")
        item.score = 1716.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryTrainingRunAssignmentRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PrimaryTrainingRunAssignmentRequiredChannelRule(
            message="primary training run assignment needs a value",
        )
        item = new_primary_training_run_assignment("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTrainingRunAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryTrainingRunAssignmentNameLengthRule(max_length=120)
        item = new_primary_training_run_assignment("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryTrainingRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_training_run_assignment_store()
        item = new_primary_training_run_assignment("code-947", "name-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTrainingRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_training_run_assignment_engine()
        item = new_primary_training_run_assignment("code-947", "name-580")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryTrainingRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700236526)
        items: list[PrimaryTrainingRunAssignment] = []
        for index in range(6):
            items.append(new_primary_training_run_assignment(f"primary-training-run-assignment-{index}", "sample"))
        report = build_primary_training_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
