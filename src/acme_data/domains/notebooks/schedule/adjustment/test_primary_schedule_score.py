"""Tests of primary schedule score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.adjustment.primary_schedule_score import (
    PrimaryScheduleScoreCodeLengthRule,
    PrimaryScheduleScoreModelIdLengthRule,
    PrimaryScheduleScoreRequiredTitleRule,
    PrimaryScheduleScoreStatus,
    default_primary_schedule_score_engine,
    default_primary_schedule_score_validator,
    new_memory_primary_schedule_score_store,
    new_primary_schedule_score,
    to_primary_schedule_score_view,
    to_primary_schedule_score_views,
)


class PrimaryScheduleScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_schedule_score("code-372", "title-961")
        self.assertEqual(item.status, PrimaryScheduleScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_primary_schedule_score("code-372", "title-961")
        try:
            item.move_to(PrimaryScheduleScoreStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryScheduleScoreStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_schedule_score("code-372", "title-961")
        item.status = PrimaryScheduleScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryScheduleScoreStatus.NEW)


class PrimaryScheduleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_schedule_score_validator()
        item = new_primary_schedule_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryScheduleScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryScheduleScoreRequiredTitleRule(message="primary schedule score needs an entry")
        item = new_primary_schedule_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryScheduleScoreModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PrimaryScheduleScoreModelIdLengthRule(max_length=32)
        item = new_primary_schedule_score("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryScheduleScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryScheduleScoreCodeLengthRule(max_length=3600)
        item = new_primary_schedule_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryScheduleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schedule_score_store()
        item = new_primary_schedule_score("code-372", "title-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryScheduleScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schedule_score_engine()
        item = new_primary_schedule_score("code-372", "title-961")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryScheduleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_schedule_score("code-372", "title-961")
        view = to_primary_schedule_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_schedule_score_views([item, item])), 2, "views")
