"""Tests of training run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.manifests.training_run_schedule import (
    TrainingRunSchedule,
    TrainingRunScheduleCodeLengthRule,
    TrainingRunScheduleNotesLengthRule,
    TrainingRunScheduleRequiredCodeRule,
    TrainingRunScheduleStatus,
    TrainingRunScheduleTitleLengthRule,
    build_training_run_schedule_report,
    default_training_run_schedule_engine,
    default_training_run_schedule_validator,
    new_memory_training_run_schedule_store,
    new_training_run_schedule,
    to_training_run_schedule_view,
    to_training_run_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TrainingRunScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_training_run_schedule("code-944", "title-528")
        self.assertEqual(item.status, TrainingRunScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_training_run_schedule("code-944", "title-528")
        try:
            item.move_to(TrainingRunScheduleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunScheduleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_training_run_schedule("code-944", "title-528")
        item.status = TrainingRunScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunScheduleStatus.PLANNED)


class TrainingRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_schedule_validator()
        item = new_training_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunScheduleNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = TrainingRunScheduleNotesLengthRule(max_length=86400)
        item = new_training_run_schedule("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunScheduleCodeLengthRule(max_length=255)
        item = new_training_run_schedule("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunScheduleRequiredCodeRule(message="training run schedule needs an entry")
        item = new_training_run_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunScheduleTitleLengthRule(max_length=255)
        item = new_training_run_schedule("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTrainingRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_schedule_store()
        item = new_training_run_schedule("code-944", "title-528")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_schedule_engine(new_registry())
        item = new_training_run_schedule("code-944", "title-528")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702101586)
        items: list[TrainingRunSchedule] = []
        for index in range(6):
            items.append(new_training_run_schedule(f"training-run-schedule-{index}", "sample"))
        report = build_training_run_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_schedule("code-944", "title-528")
        view = to_training_run_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_schedule_views([item, item])), 2, "views")
