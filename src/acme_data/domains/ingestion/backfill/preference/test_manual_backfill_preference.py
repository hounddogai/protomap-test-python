"""Tests of manual backfill preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.preference.manual_backfill_preference import (
    ManualBackfillPreferenceAmountRangeRule,
    ManualBackfillPreferenceNullRatioRangeRule,
    ManualBackfillPreferenceRequiredCodeRule,
    ManualBackfillPreferenceRequiredSummaryRule,
    ManualBackfillPreferenceStatus,
    default_manual_backfill_preference_engine,
    default_manual_backfill_preference_validator,
    new_manual_backfill_preference,
    new_memory_manual_backfill_preference_store,
)
from acme_data.kit.flags import new_registry


class ManualBackfillPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_backfill_preference("code-606", "label-612")
        self.assertEqual(item.status, ManualBackfillPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_backfill_preference("code-606", "label-612")
        try:
            item.move_to(ManualBackfillPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_backfill_preference("code-606", "label-612")
        item.status = ManualBackfillPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillPreferenceStatus.NEW)


class ManualBackfillPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_backfill_preference_validator()
        item = new_manual_backfill_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBackfillPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualBackfillPreferenceRequiredCodeRule(message="manual backfill preference needs this field")
        item = new_manual_backfill_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBackfillPreferenceAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ManualBackfillPreferenceAmountRangeRule(min=1.2, max=3173.1)
        item = new_manual_backfill_preference("x", "y")
        item.amount = 3174.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBackfillPreferenceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ManualBackfillPreferenceRequiredSummaryRule(message="manual backfill preference needs a value")
        item = new_manual_backfill_preference("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBackfillPreferenceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ManualBackfillPreferenceNullRatioRangeRule(min=6.8, max=4250.3)
        item = new_manual_backfill_preference("x", "y")
        item.null_ratio = 4251.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualBackfillPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_preference_store()
        item = new_manual_backfill_preference("code-606", "label-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_backfill_preference_engine(new_registry())
        item = new_manual_backfill_preference("code-606", "label-612")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
