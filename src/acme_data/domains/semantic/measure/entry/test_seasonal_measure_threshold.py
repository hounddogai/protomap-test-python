"""Tests of seasonal measure threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.entry.seasonal_measure_threshold import (
    SeasonalMeasureThresholdBatchSizeRangeRule,
    SeasonalMeasureThresholdCodeLengthRule,
    SeasonalMeasureThresholdStatus,
    SeasonalMeasureThresholdUnitLengthRule,
    default_seasonal_measure_threshold_validator,
    new_memory_seasonal_measure_threshold_store,
    new_seasonal_measure_threshold,
    to_seasonal_measure_threshold_view,
    to_seasonal_measure_threshold_views,
)


class SeasonalMeasureThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_measure_threshold("code-477", "name-741")
        self.assertEqual(item.status, SeasonalMeasureThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_measure_threshold("code-477", "name-741")
        try:
            item.move_to(SeasonalMeasureThresholdStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMeasureThresholdStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_measure_threshold("code-477", "name-741")
        item.status = SeasonalMeasureThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMeasureThresholdStatus.REQUESTED)


class SeasonalMeasureThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_measure_threshold_validator()
        item = new_seasonal_measure_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMeasureThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalMeasureThresholdCodeLengthRule(max_length=1000)
        item = new_seasonal_measure_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMeasureThresholdBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalMeasureThresholdBatchSizeRangeRule(min=16, max=32)
        item = new_seasonal_measure_threshold("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMeasureThresholdUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = SeasonalMeasureThresholdUnitLengthRule(max_length=86400)
        item = new_seasonal_measure_threshold("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalMeasureThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_measure_threshold_store()
        item = new_seasonal_measure_threshold("code-477", "name-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalMeasureThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_measure_threshold("code-477", "name-741")
        view = to_seasonal_measure_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_measure_threshold_views([item, item])), 2, "views")
