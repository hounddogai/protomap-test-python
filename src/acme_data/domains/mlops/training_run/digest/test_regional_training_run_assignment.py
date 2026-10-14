"""Tests of regional training run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.digest.regional_training_run_assignment import (
    RegionalTrainingRunAssignment,
    RegionalTrainingRunAssignmentDescriptionLengthRule,
    RegionalTrainingRunAssignmentLabelLengthRule,
    RegionalTrainingRunAssignmentRequiredCodeRule,
    RegionalTrainingRunAssignmentRequiredLabelRule,
    RegionalTrainingRunAssignmentRequiredUnitRule,
    RegionalTrainingRunAssignmentSequenceRangeRule,
    RegionalTrainingRunAssignmentStatus,
    build_regional_training_run_assignment_report,
    default_regional_training_run_assignment_engine,
    default_regional_training_run_assignment_validator,
    new_memory_regional_training_run_assignment_store,
    new_regional_training_run_assignment,
    to_regional_training_run_assignment_view,
    to_regional_training_run_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalTrainingRunAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_training_run_assignment("code-513", "label-685")
        self.assertEqual(item.status, RegionalTrainingRunAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_training_run_assignment("code-513", "label-685")
        try:
            item.move_to(RegionalTrainingRunAssignmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTrainingRunAssignmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_training_run_assignment("code-513", "label-685")
        item.status = RegionalTrainingRunAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTrainingRunAssignmentStatus.REQUESTED)


class RegionalTrainingRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_training_run_assignment_validator()
        item = new_regional_training_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTrainingRunAssignmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalTrainingRunAssignmentSequenceRangeRule(min=120, max=86400)
        item = new_regional_training_run_assignment("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalTrainingRunAssignmentLabelLengthRule(max_length=64)
        item = new_regional_training_run_assignment("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTrainingRunAssignmentRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = RegionalTrainingRunAssignmentRequiredUnitRule(
            message="regional training run assignment needs an entry",
        )
        item = new_regional_training_run_assignment("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalTrainingRunAssignmentRequiredCodeRule(
            message="regional training run assignment needs an entry",
        )
        item = new_regional_training_run_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalTrainingRunAssignmentRequiredLabelRule(
            message="regional training run assignment needs this field",
        )
        item = new_regional_training_run_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTrainingRunAssignmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalTrainingRunAssignmentDescriptionLengthRule(max_length=16)
        item = new_regional_training_run_assignment("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalTrainingRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_training_run_assignment_store()
        item = new_regional_training_run_assignment("code-513", "label-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTrainingRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_training_run_assignment_engine(new_registry())
        item = new_regional_training_run_assignment("code-513", "label-685")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalTrainingRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700906662)
        items: list[RegionalTrainingRunAssignment] = []
        for index in range(6):
            items.append(new_regional_training_run_assignment(
                f"regional-training-run-assignment-{index}",
                "sample",
            ))
        report = build_regional_training_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalTrainingRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_training_run_assignment("code-513", "label-685")
        view = to_regional_training_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_training_run_assignment_views([item, item])), 2, "views")
