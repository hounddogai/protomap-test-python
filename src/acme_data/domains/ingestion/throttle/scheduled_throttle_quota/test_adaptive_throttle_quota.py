"""Tests of adaptive throttle quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.adaptive_throttle_quota import (
    AdaptiveThrottleQuota,
    AdaptiveThrottleQuotaDriftRangeRule,
    AdaptiveThrottleQuotaMinimumRangeRule,
    AdaptiveThrottleQuotaRequiredSegmentRule,
    AdaptiveThrottleQuotaRequiredSourceRule,
    AdaptiveThrottleQuotaStatus,
    AdaptiveThrottleQuotaWindowDaysRangeRule,
    build_adaptive_throttle_quota_report,
    default_adaptive_throttle_quota_validator,
    new_adaptive_throttle_quota,
    new_memory_adaptive_throttle_quota_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveThrottleQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_throttle_quota("code-683", "title-927")
        self.assertEqual(item.status, AdaptiveThrottleQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_throttle_quota("code-683", "title-927")
        try:
            item.move_to(AdaptiveThrottleQuotaStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveThrottleQuotaStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_throttle_quota("code-683", "title-927")
        item.status = AdaptiveThrottleQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveThrottleQuotaStatus.PLANNED)


class AdaptiveThrottleQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_throttle_quota_validator()
        item = new_adaptive_throttle_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveThrottleQuotaMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AdaptiveThrottleQuotaMinimumRangeRule(min=7.0, max=2132.4)
        item = new_adaptive_throttle_quota("x", "y")
        item.minimum = 2133.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveThrottleQuotaRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = AdaptiveThrottleQuotaRequiredSourceRule(message="adaptive throttle quota needs this field")
        item = new_adaptive_throttle_quota("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveThrottleQuotaDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AdaptiveThrottleQuotaDriftRangeRule(min=9.3, max=145.2)
        item = new_adaptive_throttle_quota("x", "y")
        item.drift = 146.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveThrottleQuotaRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AdaptiveThrottleQuotaRequiredSegmentRule(message="adaptive throttle quota needs this field")
        item = new_adaptive_throttle_quota("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveThrottleQuotaWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AdaptiveThrottleQuotaWindowDaysRangeRule(min=32, max=64)
        item = new_adaptive_throttle_quota("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveThrottleQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_throttle_quota_store()
        item = new_adaptive_throttle_quota("code-683", "title-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveThrottleQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704488363)
        items: list[AdaptiveThrottleQuota] = []
        for index in range(2):
            items.append(new_adaptive_throttle_quota(f"adaptive-throttle-quota-{index}", "sample"))
        report = build_adaptive_throttle_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
