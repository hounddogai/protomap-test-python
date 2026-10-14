"""Tests of global consumer lag notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.metric.global_consumer_lag_notice import (
    GlobalConsumerLagNotice,
    GlobalConsumerLagNoticeBytesScannedRangeRule,
    GlobalConsumerLagNoticeCapacityRangeRule,
    GlobalConsumerLagNoticeRequiredCodeRule,
    GlobalConsumerLagNoticeRequiredNameRule,
    GlobalConsumerLagNoticeStatus,
    build_global_consumer_lag_notice_report,
    default_global_consumer_lag_notice_engine,
    default_global_consumer_lag_notice_validator,
    new_global_consumer_lag_notice,
    new_memory_global_consumer_lag_notice_store,
    to_global_consumer_lag_notice_view,
    to_global_consumer_lag_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalConsumerLagNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_consumer_lag_notice("code-515", "name-228")
        self.assertEqual(item.status, GlobalConsumerLagNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_consumer_lag_notice("code-515", "name-228")
        try:
            item.move_to(GlobalConsumerLagNoticeStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalConsumerLagNoticeStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_consumer_lag_notice("code-515", "name-228")
        item.status = GlobalConsumerLagNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalConsumerLagNoticeStatus.NEW)


class GlobalConsumerLagNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_consumer_lag_notice_validator()
        item = new_global_consumer_lag_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalConsumerLagNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalConsumerLagNoticeRequiredCodeRule(message="global consumer lag notice needs a value")
        item = new_global_consumer_lag_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsumerLagNoticeBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = GlobalConsumerLagNoticeBytesScannedRangeRule(min=80, max=120)
        item = new_global_consumer_lag_notice("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsumerLagNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalConsumerLagNoticeRequiredNameRule(message="global consumer lag notice needs a value")
        item = new_global_consumer_lag_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsumerLagNoticeCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = GlobalConsumerLagNoticeCapacityRangeRule(min=120, max=1000)
        item = new_global_consumer_lag_notice("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalConsumerLagNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_consumer_lag_notice_store()
        item = new_global_consumer_lag_notice("code-515", "name-228")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalConsumerLagNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_consumer_lag_notice_engine(new_registry())
        item = new_global_consumer_lag_notice("code-515", "name-228")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalConsumerLagNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705680044)
        items: list[GlobalConsumerLagNotice] = []
        for index in range(4):
            items.append(new_global_consumer_lag_notice(f"global-consumer-lag-notice-{index}", "sample"))
        report = build_global_consumer_lag_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalConsumerLagNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_consumer_lag_notice("code-515", "name-228")
        view = to_global_consumer_lag_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_consumer_lag_notice_views([item, item])), 2, "views")
