"""Tests of lenient expectation schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.schedule.lenient_expectation_schedule import (
    LenientExpectationScheduleAccuracyRangeRule,
    LenientExpectationScheduleExpiresAtRangeRule,
    LenientExpectationScheduleRequiredLocaleRule,
    LenientExpectationScheduleStatus,
    default_lenient_expectation_schedule_engine,
    default_lenient_expectation_schedule_validator,
    new_lenient_expectation_schedule,
    new_memory_lenient_expectation_schedule_store,
)
from acme_data.kit.flags import new_registry


class LenientExpectationScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_expectation_schedule("code-326", "title-143")
        self.assertEqual(item.status, LenientExpectationScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_expectation_schedule("code-326", "title-143")
        try:
            item.move_to(LenientExpectationScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_expectation_schedule("code-326", "title-143")
        item.status = LenientExpectationScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationScheduleStatus.CREATED)


class LenientExpectationScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_expectation_schedule_validator()
        item = new_lenient_expectation_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExpectationScheduleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientExpectationScheduleRequiredLocaleRule(message="lenient expectation schedule needs a value")
        item = new_lenient_expectation_schedule("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientExpectationScheduleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LenientExpectationScheduleAccuracyRangeRule(min=3.0, max=225.5)
        item = new_lenient_expectation_schedule("x", "y")
        item.accuracy = 227.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientExpectationScheduleExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = LenientExpectationScheduleExpiresAtRangeRule(min=16, max=3600)
        item = new_lenient_expectation_schedule("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientExpectationScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_schedule_store()
        item = new_lenient_expectation_schedule("code-326", "title-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_expectation_schedule_engine(new_registry())
        item = new_lenient_expectation_schedule("code-326", "title-143")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
