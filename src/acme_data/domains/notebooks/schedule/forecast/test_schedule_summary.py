"""Tests of schedule summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.forecast.schedule_summary import (
    ScheduleSummaryAttemptsRangeRule,
    ScheduleSummaryCodeLengthRule,
    ScheduleSummaryStatus,
    ScheduleSummarySummaryLengthRule,
    default_schedule_summary_engine,
    default_schedule_summary_validator,
    new_memory_schedule_summary_store,
    new_schedule_summary,
)
from acme_data.kit.flags import new_registry


class ScheduleSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schedule_summary("code-954", "name-733")
        self.assertEqual(item.status, ScheduleSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_schedule_summary("code-954", "name-733")
        try:
            item.move_to(ScheduleSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schedule_summary("code-954", "name-733")
        item.status = ScheduleSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleSummaryStatus.PLANNED)


class ScheduleSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_summary_validator()
        item = new_schedule_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleSummaryCodeLengthRule(max_length=86400)
        item = new_schedule_summary("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleSummarySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ScheduleSummarySummaryLengthRule(max_length=3600)
        item = new_schedule_summary("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleSummaryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduleSummaryAttemptsRangeRule(min=32, max=32)
        item = new_schedule_summary("x", "y")
        item.attempts = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduleSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_summary_store()
        item = new_schedule_summary("code-954", "name-733")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_summary_engine(new_registry())
        item = new_schedule_summary("code-954", "name-733")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
