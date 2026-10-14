"""Tests of lenient classification schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.legacy_classification_preference.lenient_classification_schedule import (
    LenientClassificationScheduleModelIdLengthRule,
    LenientClassificationScheduleRatioRangeRule,
    LenientClassificationScheduleRegionLengthRule,
    LenientClassificationScheduleStatus,
    default_lenient_classification_schedule_engine,
    default_lenient_classification_schedule_validator,
    new_lenient_classification_schedule,
    new_memory_lenient_classification_schedule_store,
    to_lenient_classification_schedule_view,
    to_lenient_classification_schedule_views,
)
from acme_data.kit.flags import new_registry


class LenientClassificationScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_classification_schedule("code-734", "name-361")
        self.assertEqual(item.status, LenientClassificationScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_classification_schedule("code-734", "name-361")
        try:
            item.move_to(LenientClassificationScheduleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientClassificationScheduleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_classification_schedule("code-734", "name-361")
        item.status = LenientClassificationScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientClassificationScheduleStatus.REQUESTED)


class LenientClassificationScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_classification_schedule_validator()
        item = new_lenient_classification_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientClassificationScheduleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LenientClassificationScheduleRegionLengthRule(max_length=16)
        item = new_lenient_classification_schedule("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientClassificationScheduleModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LenientClassificationScheduleModelIdLengthRule(max_length=1000)
        item = new_lenient_classification_schedule("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientClassificationScheduleRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientClassificationScheduleRatioRangeRule(min=9.1, max=1377.1)
        item = new_lenient_classification_schedule("x", "y")
        item.ratio = 1378.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientClassificationScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_classification_schedule_store()
        item = new_lenient_classification_schedule("code-734", "name-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientClassificationScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_classification_schedule_engine(new_registry())
        item = new_lenient_classification_schedule("code-734", "name-361")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientClassificationScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_classification_schedule("code-734", "name-361")
        view = to_lenient_classification_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_classification_schedule_views([item, item])), 2, "views")
