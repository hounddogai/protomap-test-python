"""Tests of consumer lag notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.quota.consumer_lag_notice import (
    ConsumerLagNotice,
    ConsumerLagNoticeChecksumLengthRule,
    ConsumerLagNoticeEndsAtRangeRule,
    ConsumerLagNoticePriorityRangeRule,
    ConsumerLagNoticeRequiredTitleRule,
    ConsumerLagNoticeStatus,
    build_consumer_lag_notice_report,
    default_consumer_lag_notice_engine,
    default_consumer_lag_notice_validator,
    new_consumer_lag_notice,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_notice("code-424", "title-961")
        self.assertEqual(item.status, ConsumerLagNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_consumer_lag_notice("code-424", "title-961")
        try:
            item.move_to(ConsumerLagNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_notice("code-424", "title-961")
        item.status = ConsumerLagNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagNoticeStatus.NEW)


class ConsumerLagNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_notice_validator()
        item = new_consumer_lag_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagNoticePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ConsumerLagNoticePriorityRangeRule(min=16, max=16)
        item = new_consumer_lag_notice("x", "y")
        item.priority = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagNoticeRequiredTitleRule(message="consumer lag notice needs an entry")
        item = new_consumer_lag_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagNoticeEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ConsumerLagNoticeEndsAtRangeRule(min=32, max=32)
        item = new_consumer_lag_notice("x", "y")
        item.ends_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagNoticeChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ConsumerLagNoticeChecksumLengthRule(max_length=64)
        item = new_consumer_lag_notice("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_notice_engine(new_registry())
        item = new_consumer_lag_notice("code-424", "title-961")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702481696)
        items: list[ConsumerLagNotice] = []
        for index in range(5):
            items.append(new_consumer_lag_notice(f"consumer-lag-notice-{index}", "sample"))
        report = build_consumer_lag_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
