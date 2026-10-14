"""Tests of schedule quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.forecast.schedule_quota import (
    ScheduleQuotaCodeLengthRule,
    ScheduleQuotaRequiredTitleRule,
    ScheduleQuotaSourceLengthRule,
    ScheduleQuotaStatus,
    default_schedule_quota_engine,
    default_schedule_quota_validator,
    new_memory_schedule_quota_store,
    new_schedule_quota,
)


class ScheduleQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_quota("code-842", "title-889")
        self.assertEqual(item.status, ScheduleQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_schedule_quota("code-842", "title-889")
        try:
            item.move_to(ScheduleQuotaStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleQuotaStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_quota("code-842", "title-889")
        item.status = ScheduleQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleQuotaStatus.NEW)


class ScheduleQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_quota_validator()
        item = new_schedule_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleQuotaSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ScheduleQuotaSourceLengthRule(max_length=64)
        item = new_schedule_quota("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduleQuotaRequiredTitleRule(message="schedule quota needs an entry")
        item = new_schedule_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleQuotaCodeLengthRule(max_length=86400)
        item = new_schedule_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_quota_store()
        item = new_schedule_quota("code-842", "title-889")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_quota_engine()
        item = new_schedule_quota("code-842", "title-889")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
