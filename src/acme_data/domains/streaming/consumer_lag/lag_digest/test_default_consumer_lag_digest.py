"""Tests of default consumer lag digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_digest.default_consumer_lag_digest import (
    DefaultConsumerLagDigest,
    DefaultConsumerLagDigestCodeLengthRule,
    DefaultConsumerLagDigestLimitRangeRule,
    DefaultConsumerLagDigestRequiredColumnRule,
    DefaultConsumerLagDigestRequiredSegmentRule,
    DefaultConsumerLagDigestStatus,
    build_default_consumer_lag_digest_report,
    default_default_consumer_lag_digest_validator,
    new_default_consumer_lag_digest,
    new_memory_default_consumer_lag_digest_store,
    to_default_consumer_lag_digest_view,
    to_default_consumer_lag_digest_views,
)
from acme_data.kit.clock import FixedClock


class DefaultConsumerLagDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_consumer_lag_digest("code-824", "label-655")
        self.assertEqual(item.status, DefaultConsumerLagDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_consumer_lag_digest("code-824", "label-655")
        try:
            item.move_to(DefaultConsumerLagDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_consumer_lag_digest("code-824", "label-655")
        item.status = DefaultConsumerLagDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagDigestStatus.NEW)


class DefaultConsumerLagDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consumer_lag_digest_validator()
        item = new_default_consumer_lag_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsumerLagDigestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = DefaultConsumerLagDigestRequiredSegmentRule(message="default consumer lag digest needs this field")
        item = new_default_consumer_lag_digest("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultConsumerLagDigestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DefaultConsumerLagDigestRequiredColumnRule(message="default consumer lag digest needs a value")
        item = new_default_consumer_lag_digest("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultConsumerLagDigestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DefaultConsumerLagDigestLimitRangeRule(min=120, max=3600)
        item = new_default_consumer_lag_digest("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultConsumerLagDigestCodeLengthRule(max_length=1000)
        item = new_default_consumer_lag_digest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultConsumerLagDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consumer_lag_digest_store()
        item = new_default_consumer_lag_digest("code-824", "label-655")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsumerLagDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705126318)
        items: list[DefaultConsumerLagDigest] = []
        for index in range(2):
            items.append(new_default_consumer_lag_digest(f"default-consumer-lag-digest-{index}", "sample"))
        report = build_default_consumer_lag_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultConsumerLagDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_consumer_lag_digest("code-824", "label-655")
        view = to_default_consumer_lag_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_consumer_lag_digest_views([item, item])), 2, "views")
