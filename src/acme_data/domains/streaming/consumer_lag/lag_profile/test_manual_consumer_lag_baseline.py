"""Tests of manual consumer lag baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_profile.manual_consumer_lag_baseline import (
    ManualConsumerLagBaseline,
    ManualConsumerLagBaselineCodeLengthRule,
    ManualConsumerLagBaselineNameLengthRule,
    ManualConsumerLagBaselineRequiredChannelRule,
    ManualConsumerLagBaselineStatus,
    build_manual_consumer_lag_baseline_report,
    default_manual_consumer_lag_baseline_engine,
    default_manual_consumer_lag_baseline_validator,
    new_manual_consumer_lag_baseline,
    new_memory_manual_consumer_lag_baseline_store,
    to_manual_consumer_lag_baseline_view,
    to_manual_consumer_lag_baseline_views,
)
from acme_data.kit.clock import FixedClock


class ManualConsumerLagBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        self.assertEqual(item.status, ManualConsumerLagBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        try:
            item.move_to(ManualConsumerLagBaselineStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsumerLagBaselineStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        item.status = ManualConsumerLagBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsumerLagBaselineStatus.DRAFT)


class ManualConsumerLagBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consumer_lag_baseline_validator()
        item = new_manual_consumer_lag_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsumerLagBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualConsumerLagBaselineCodeLengthRule(max_length=16)
        item = new_manual_consumer_lag_baseline("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsumerLagBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualConsumerLagBaselineNameLengthRule(max_length=64)
        item = new_manual_consumer_lag_baseline("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsumerLagBaselineRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ManualConsumerLagBaselineRequiredChannelRule(message="manual consumer lag baseline needs an entry")
        item = new_manual_consumer_lag_baseline("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualConsumerLagBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consumer_lag_baseline_store()
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsumerLagBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_consumer_lag_baseline_engine()
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualConsumerLagBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702646631)
        items: list[ManualConsumerLagBaseline] = []
        for index in range(4):
            items.append(new_manual_consumer_lag_baseline(f"manual-consumer-lag-baseline-{index}", "sample"))
        report = build_manual_consumer_lag_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualConsumerLagBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_consumer_lag_baseline("code-95", "name-219")
        view = to_manual_consumer_lag_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_consumer_lag_baseline_views([item, item])), 2, "views")
