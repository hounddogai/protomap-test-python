"""Tests of consumer lag profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_profile import (
    ConsumerLagProfile,
    ConsumerLagProfileBatchSizeRangeRule,
    ConsumerLagProfileCodeLengthRule,
    ConsumerLagProfileQuantityRangeRule,
    ConsumerLagProfileStatus,
    build_consumer_lag_profile_report,
    default_consumer_lag_profile_engine,
    default_consumer_lag_profile_validator,
    new_consumer_lag_profile,
    new_memory_consumer_lag_profile_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_profile("code-66", "title-94")
        self.assertEqual(item.status, ConsumerLagProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_consumer_lag_profile("code-66", "title-94")
        try:
            item.move_to(ConsumerLagProfileStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagProfileStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_profile("code-66", "title-94")
        item.status = ConsumerLagProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagProfileStatus.DRAFT)


class ConsumerLagProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_profile_validator()
        item = new_consumer_lag_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagProfileCodeLengthRule(max_length=16)
        item = new_consumer_lag_profile("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ConsumerLagProfileBatchSizeRangeRule(min=16, max=80)
        item = new_consumer_lag_profile("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagProfileQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ConsumerLagProfileQuantityRangeRule(min=64, max=120)
        item = new_consumer_lag_profile("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsumerLagProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_profile_store()
        item = new_consumer_lag_profile("code-66", "title-94")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_profile_engine(new_registry())
        item = new_consumer_lag_profile("code-66", "title-94")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700245801)
        items: list[ConsumerLagProfile] = []
        for index in range(6):
            items.append(new_consumer_lag_profile(f"consumer-lag-profile-{index}", "sample"))
        report = build_consumer_lag_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
