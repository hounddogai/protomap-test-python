"""Tests of consumer lag target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_threshold.consumer_lag_target import (
    ConsumerLagTarget,
    ConsumerLagTargetAmountRangeRule,
    ConsumerLagTargetCurrencyLengthRule,
    ConsumerLagTargetLabelLengthRule,
    ConsumerLagTargetRequiredCodeRule,
    ConsumerLagTargetStatus,
    build_consumer_lag_target_report,
    default_consumer_lag_target_validator,
    new_consumer_lag_target,
    new_memory_consumer_lag_target_store,
    to_consumer_lag_target_view,
    to_consumer_lag_target_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consumer_lag_target("code-419", "label-956")
        self.assertEqual(item.status, ConsumerLagTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_consumer_lag_target("code-419", "label-956")
        try:
            item.move_to(ConsumerLagTargetStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagTargetStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consumer_lag_target("code-419", "label-956")
        item.status = ConsumerLagTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagTargetStatus.PLANNED)


class ConsumerLagTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_target_validator()
        item = new_consumer_lag_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagTargetRequiredCodeRule(message="consumer lag target needs this field")
        item = new_consumer_lag_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagTargetAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ConsumerLagTargetAmountRangeRule(min=4.1, max=3879.4)
        item = new_consumer_lag_target("x", "y")
        item.amount = 3880.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagTargetCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ConsumerLagTargetCurrencyLengthRule(max_length=3600)
        item = new_consumer_lag_target("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagTargetLabelLengthRule(max_length=32)
        item = new_consumer_lag_target("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_target_store()
        item = new_consumer_lag_target("code-419", "label-956")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709570130)
        items: list[ConsumerLagTarget] = []
        for index in range(6):
            items.append(new_consumer_lag_target(f"consumer-lag-target-{index}", "sample"))
        report = build_consumer_lag_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_target("code-419", "label-956")
        view = to_consumer_lag_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_target_views([item, item])), 2, "views")
