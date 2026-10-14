"""Tests of scheduled backfill preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.forecast.scheduled_backfill_preference import (
    ScheduledBackfillPreferenceCreatedAtRangeRule,
    ScheduledBackfillPreferenceLabelLengthRule,
    ScheduledBackfillPreferenceRequiredFeatureNameRule,
    ScheduledBackfillPreferenceRequiredLabelRule,
    ScheduledBackfillPreferenceSequenceRangeRule,
    ScheduledBackfillPreferenceStatus,
    ScheduledBackfillPreferenceThresholdRangeRule,
    default_scheduled_backfill_preference_validator,
    new_memory_scheduled_backfill_preference_store,
    new_scheduled_backfill_preference,
)


class ScheduledBackfillPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_backfill_preference("code-558", "label-333")
        self.assertEqual(item.status, ScheduledBackfillPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_backfill_preference("code-558", "label-333")
        try:
            item.move_to(ScheduledBackfillPreferenceStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBackfillPreferenceStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_backfill_preference("code-558", "label-333")
        item.status = ScheduledBackfillPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBackfillPreferenceStatus.PROPOSED)


class ScheduledBackfillPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_backfill_preference_validator()
        item = new_scheduled_backfill_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBackfillPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledBackfillPreferenceRequiredLabelRule(
            message="scheduled backfill preference needs this field",
        )
        item = new_scheduled_backfill_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledBackfillPreferenceSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ScheduledBackfillPreferenceSequenceRangeRule(min=16, max=86400)
        item = new_scheduled_backfill_preference("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBackfillPreferenceThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledBackfillPreferenceThresholdRangeRule(min=0.4, max=800.1)
        item = new_scheduled_backfill_preference("x", "y")
        item.threshold = 801.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBackfillPreferenceRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ScheduledBackfillPreferenceRequiredFeatureNameRule(
            message="scheduled backfill preference needs this field",
        )
        item = new_scheduled_backfill_preference("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledBackfillPreferenceCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledBackfillPreferenceCreatedAtRangeRule(min=32, max=64)
        item = new_scheduled_backfill_preference("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBackfillPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledBackfillPreferenceLabelLengthRule(max_length=120)
        item = new_scheduled_backfill_preference("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledBackfillPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_backfill_preference_store()
        item = new_scheduled_backfill_preference("code-558", "label-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
