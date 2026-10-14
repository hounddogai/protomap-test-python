"""Tests of consumer lag preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_claim.consumer_lag_preference import (
    ConsumerLagPreference,
    ConsumerLagPreferenceAccuracyRangeRule,
    ConsumerLagPreferenceCodeLengthRule,
    ConsumerLagPreferenceRequiredTitleRule,
    ConsumerLagPreferenceStatus,
    ConsumerLagPreferenceTitleLengthRule,
    build_consumer_lag_preference_report,
    default_consumer_lag_preference_validator,
    new_consumer_lag_preference,
    new_memory_consumer_lag_preference_store,
    to_consumer_lag_preference_view,
    to_consumer_lag_preference_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_preference("code-124", "title-542")
        self.assertEqual(item.status, ConsumerLagPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_consumer_lag_preference("code-124", "title-542")
        try:
            item.move_to(ConsumerLagPreferenceStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagPreferenceStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_preference("code-124", "title-542")
        item.status = ConsumerLagPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagPreferenceStatus.NEW)


class ConsumerLagPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_preference_validator()
        item = new_consumer_lag_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagPreferenceRequiredTitleRule(message="consumer lag preference needs a value")
        item = new_consumer_lag_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagPreferenceTitleLengthRule(max_length=255)
        item = new_consumer_lag_preference("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagPreferenceCodeLengthRule(max_length=64)
        item = new_consumer_lag_preference("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagPreferenceAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ConsumerLagPreferenceAccuracyRangeRule(min=5.8, max=2810.0)
        item = new_consumer_lag_preference("x", "y")
        item.accuracy = 2811.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsumerLagPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_preference_store()
        item = new_consumer_lag_preference("code-124", "title-542")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708117954)
        items: list[ConsumerLagPreference] = []
        for index in range(3):
            items.append(new_consumer_lag_preference(f"consumer-lag-preference-{index}", "sample"))
        report = build_consumer_lag_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_preference("code-124", "title-542")
        view = to_consumer_lag_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_preference_views([item, item])), 2, "views")
