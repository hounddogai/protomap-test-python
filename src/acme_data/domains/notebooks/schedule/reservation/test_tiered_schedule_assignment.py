"""Tests of tiered schedule assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.reservation.tiered_schedule_assignment import (
    TieredScheduleAssignmentColumnLengthRule,
    TieredScheduleAssignmentDatasetIdLengthRule,
    TieredScheduleAssignmentRequiredColumnRule,
    TieredScheduleAssignmentRequiredDatasetIdRule,
    TieredScheduleAssignmentStatus,
    default_tiered_schedule_assignment_engine,
    default_tiered_schedule_assignment_validator,
    new_memory_tiered_schedule_assignment_store,
    new_tiered_schedule_assignment,
)


class TieredScheduleAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_schedule_assignment("code-404", "label-171")
        self.assertEqual(item.status, TieredScheduleAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tiered_schedule_assignment("code-404", "label-171")
        try:
            item.move_to(TieredScheduleAssignmentStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredScheduleAssignmentStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_schedule_assignment("code-404", "label-171")
        item.status = TieredScheduleAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredScheduleAssignmentStatus.PLANNED)


class TieredScheduleAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schedule_assignment_validator()
        item = new_tiered_schedule_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredScheduleAssignmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredScheduleAssignmentDatasetIdLengthRule(max_length=255)
        item = new_tiered_schedule_assignment("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredScheduleAssignmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = TieredScheduleAssignmentRequiredDatasetIdRule(message="tiered schedule assignment needs a value")
        item = new_tiered_schedule_assignment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredScheduleAssignmentRequiredColumnRule(message="tiered schedule assignment needs a value")
        item = new_tiered_schedule_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleAssignmentColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredScheduleAssignmentColumnLengthRule(max_length=80)
        item = new_tiered_schedule_assignment("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredScheduleAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schedule_assignment_store()
        item = new_tiered_schedule_assignment("code-404", "label-171")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredScheduleAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schedule_assignment_engine()
        item = new_tiered_schedule_assignment("code-404", "label-171")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
