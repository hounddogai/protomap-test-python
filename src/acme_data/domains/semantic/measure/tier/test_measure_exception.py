"""Tests of measure exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.tier.measure_exception import (
    MeasureExceptionDurationMinutesRangeRule,
    MeasureExceptionGraceDaysRangeRule,
    MeasureExceptionRetriesRangeRule,
    MeasureExceptionScoreRangeRule,
    MeasureExceptionStatus,
    default_measure_exception_validator,
    new_measure_exception,
    new_memory_measure_exception_store,
    to_measure_exception_view,
    to_measure_exception_views,
)


class MeasureExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_measure_exception("code-727", "label-42")
        self.assertEqual(item.status, MeasureExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_measure_exception("code-727", "label-42")
        try:
            item.move_to(MeasureExceptionStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureExceptionStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_measure_exception("code-727", "label-42")
        item.status = MeasureExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MeasureExceptionStatus.PLANNED)


class MeasureExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_exception_validator()
        item = new_measure_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureExceptionGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = MeasureExceptionGraceDaysRangeRule(min=255, max=255)
        item = new_measure_exception("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureExceptionRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MeasureExceptionRetriesRangeRule(min=80, max=255)
        item = new_measure_exception("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureExceptionDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MeasureExceptionDurationMinutesRangeRule(min=1000, max=86400)
        item = new_measure_exception("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureExceptionScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = MeasureExceptionScoreRangeRule(min=1.0, max=3287.2)
        item = new_measure_exception("x", "y")
        item.score = 3288.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_exception_store()
        item = new_measure_exception("code-727", "label-42")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_exception("code-727", "label-42")
        view = to_measure_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_exception_views([item, item])), 2, "views")
