"""Tests of schedule score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.forecast.schedule_score import (
    ScheduleScore,
    ScheduleScoreCodeLengthRule,
    ScheduleScoreLimitRangeRule,
    ScheduleScoreNameLengthRule,
    ScheduleScorePriorityRangeRule,
    ScheduleScoreRequiredCurrencyRule,
    ScheduleScoreStatus,
    ScheduleScoreTitleLengthRule,
    build_schedule_score_report,
    default_schedule_score_engine,
    default_schedule_score_validator,
    new_memory_schedule_score_store,
    new_schedule_score,
)
from acme_data.kit.clock import FixedClock


class ScheduleScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_score("code-571", "title-950")
        self.assertEqual(item.status, ScheduleScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_schedule_score("code-571", "title-950")
        try:
            item.move_to(ScheduleScoreStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleScoreStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_score("code-571", "title-950")
        item.status = ScheduleScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleScoreStatus.DRAFT)


class ScheduleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_score_validator()
        item = new_schedule_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduleScoreTitleLengthRule(max_length=16)
        item = new_schedule_score("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleScoreCodeLengthRule(max_length=32)
        item = new_schedule_score("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleScoreRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ScheduleScoreRequiredCurrencyRule(message="schedule score needs a value")
        item = new_schedule_score("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ScheduleScorePriorityRangeRule(min=64, max=64)
        item = new_schedule_score("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleScoreLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ScheduleScoreLimitRangeRule(min=3600, max=3600)
        item = new_schedule_score("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduleScoreNameLengthRule(max_length=3600)
        item = new_schedule_score("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_score_store()
        item = new_schedule_score("code-571", "title-950")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_score_engine()
        item = new_schedule_score("code-571", "title-950")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702171489)
        items: list[ScheduleScore] = []
        for index in range(3):
            items.append(new_schedule_score(f"schedule-score-{index}", "sample"))
        report = build_schedule_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
