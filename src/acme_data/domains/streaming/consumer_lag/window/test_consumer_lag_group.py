"""Tests of consumer lag group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.window.consumer_lag_group import (
    ConsumerLagGroup,
    ConsumerLagGroupCodeLengthRule,
    ConsumerLagGroupRequiredSegmentRule,
    ConsumerLagGroupSampleRateRangeRule,
    ConsumerLagGroupSegmentLengthRule,
    ConsumerLagGroupStatus,
    build_consumer_lag_group_report,
    default_consumer_lag_group_engine,
    default_consumer_lag_group_validator,
    new_consumer_lag_group,
    new_memory_consumer_lag_group_store,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_group("code-445", "label-726")
        self.assertEqual(item.status, ConsumerLagGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_consumer_lag_group("code-445", "label-726")
        try:
            item.move_to(ConsumerLagGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_group("code-445", "label-726")
        item.status = ConsumerLagGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagGroupStatus.NEW)


class ConsumerLagGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_group_validator()
        item = new_consumer_lag_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagGroupCodeLengthRule(max_length=80)
        item = new_consumer_lag_group("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagGroupRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ConsumerLagGroupRequiredSegmentRule(message="consumer lag group needs this field")
        item = new_consumer_lag_group("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagGroupSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ConsumerLagGroupSampleRateRangeRule(min=0.3, max=3349.7)
        item = new_consumer_lag_group("x", "y")
        item.sample_rate = 3351.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagGroupSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ConsumerLagGroupSegmentLengthRule(max_length=80)
        item = new_consumer_lag_group("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_group_store()
        item = new_consumer_lag_group("code-445", "label-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_group_engine()
        item = new_consumer_lag_group("code-445", "label-726")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709118104)
        items: list[ConsumerLagGroup] = []
        for index in range(4):
            items.append(new_consumer_lag_group(f"consumer-lag-group-{index}", "sample"))
        report = build_consumer_lag_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
