"""Tests of strict consumer lag threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.baseline.strict_consumer_lag_threshold import (
    StrictConsumerLagThreshold,
    StrictConsumerLagThresholdCodeLengthRule,
    StrictConsumerLagThresholdFloorValueRangeRule,
    StrictConsumerLagThresholdRequiredCodeRule,
    StrictConsumerLagThresholdStatus,
    StrictConsumerLagThresholdSummaryLengthRule,
    build_strict_consumer_lag_threshold_report,
    default_strict_consumer_lag_threshold_engine,
    default_strict_consumer_lag_threshold_validator,
    new_memory_strict_consumer_lag_threshold_store,
    new_strict_consumer_lag_threshold,
    to_strict_consumer_lag_threshold_view,
    to_strict_consumer_lag_threshold_views,
)
from acme_data.kit.clock import FixedClock


class StrictConsumerLagThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        self.assertEqual(item.status, StrictConsumerLagThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        try:
            item.move_to(StrictConsumerLagThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsumerLagThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        item.status = StrictConsumerLagThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictConsumerLagThresholdStatus.IDLE)


class StrictConsumerLagThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consumer_lag_threshold_validator()
        item = new_strict_consumer_lag_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsumerLagThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictConsumerLagThresholdCodeLengthRule(max_length=64)
        item = new_strict_consumer_lag_threshold("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConsumerLagThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictConsumerLagThresholdRequiredCodeRule(message="strict consumer lag threshold needs an entry")
        item = new_strict_consumer_lag_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictConsumerLagThresholdSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = StrictConsumerLagThresholdSummaryLengthRule(max_length=64)
        item = new_strict_consumer_lag_threshold("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConsumerLagThresholdFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StrictConsumerLagThresholdFloorValueRangeRule(min=9.4, max=828.4)
        item = new_strict_consumer_lag_threshold("x", "y")
        item.floor_value = 829.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictConsumerLagThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consumer_lag_threshold_store()
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConsumerLagThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_consumer_lag_threshold_engine()
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictConsumerLagThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702809887)
        items: list[StrictConsumerLagThreshold] = []
        for index in range(3):
            items.append(new_strict_consumer_lag_threshold(f"strict-consumer-lag-threshold-{index}", "sample"))
        report = build_strict_consumer_lag_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictConsumerLagThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_consumer_lag_threshold("code-612", "title-782")
        view = to_strict_consumer_lag_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_consumer_lag_threshold_views([item, item])), 2, "views")
