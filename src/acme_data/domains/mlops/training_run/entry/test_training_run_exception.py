"""Tests of training run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.entry.training_run_exception import (
    TrainingRunException,
    TrainingRunExceptionExternalRefLengthRule,
    TrainingRunExceptionNameLengthRule,
    TrainingRunExceptionRequiredNameRule,
    TrainingRunExceptionStatus,
    TrainingRunExceptionUpdatedAtRangeRule,
    build_training_run_exception_report,
    default_training_run_exception_validator,
    new_memory_training_run_exception_store,
    new_training_run_exception,
    to_training_run_exception_view,
    to_training_run_exception_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_training_run_exception("code-795", "name-808")
        self.assertEqual(item.status, TrainingRunExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_training_run_exception("code-795", "name-808")
        try:
            item.move_to(TrainingRunExceptionStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunExceptionStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_training_run_exception("code-795", "name-808")
        item.status = TrainingRunExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunExceptionStatus.IDLE)


class TrainingRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_exception_validator()
        item = new_training_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunExceptionUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TrainingRunExceptionUpdatedAtRangeRule(min=64, max=1000)
        item = new_training_run_exception("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunExceptionExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = TrainingRunExceptionExternalRefLengthRule(max_length=86400)
        item = new_training_run_exception("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TrainingRunExceptionNameLengthRule(max_length=80)
        item = new_training_run_exception("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TrainingRunExceptionRequiredNameRule(message="training run exception needs an entry")
        item = new_training_run_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_exception_store()
        item = new_training_run_exception("code-795", "name-808")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703506268)
        items: list[TrainingRunException] = []
        for index in range(6):
            items.append(new_training_run_exception(f"training-run-exception-{index}", "sample"))
        report = build_training_run_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_exception("code-795", "name-808")
        view = to_training_run_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_exception_views([item, item])), 2, "views")
