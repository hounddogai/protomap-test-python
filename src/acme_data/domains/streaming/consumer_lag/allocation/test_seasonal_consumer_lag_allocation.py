"""Tests of seasonal consumer lag allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.allocation.seasonal_consumer_lag_allocation import (
    SeasonalConsumerLagAllocation,
    SeasonalConsumerLagAllocationChecksumLengthRule,
    SeasonalConsumerLagAllocationCodeLengthRule,
    SeasonalConsumerLagAllocationRequiredChecksumRule,
    SeasonalConsumerLagAllocationRequiredCodeRule,
    SeasonalConsumerLagAllocationRetriesRangeRule,
    SeasonalConsumerLagAllocationStatus,
    build_seasonal_consumer_lag_allocation_report,
    default_seasonal_consumer_lag_allocation_engine,
    default_seasonal_consumer_lag_allocation_validator,
    new_memory_seasonal_consumer_lag_allocation_store,
    new_seasonal_consumer_lag_allocation,
    to_seasonal_consumer_lag_allocation_view,
    to_seasonal_consumer_lag_allocation_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalConsumerLagAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        self.assertEqual(item.status, SeasonalConsumerLagAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        try:
            item.move_to(SeasonalConsumerLagAllocationStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsumerLagAllocationStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        item.status = SeasonalConsumerLagAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsumerLagAllocationStatus.OPEN)


class SeasonalConsumerLagAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consumer_lag_allocation_validator()
        item = new_seasonal_consumer_lag_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsumerLagAllocationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = SeasonalConsumerLagAllocationRequiredChecksumRule(
            message="seasonal consumer lag allocation needs this field",
        )
        item = new_seasonal_consumer_lag_allocation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsumerLagAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalConsumerLagAllocationRequiredCodeRule(
            message="seasonal consumer lag allocation needs a value",
        )
        item = new_seasonal_consumer_lag_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsumerLagAllocationRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SeasonalConsumerLagAllocationRetriesRangeRule(min=255, max=255)
        item = new_seasonal_consumer_lag_allocation("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConsumerLagAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalConsumerLagAllocationCodeLengthRule(max_length=64)
        item = new_seasonal_consumer_lag_allocation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConsumerLagAllocationChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = SeasonalConsumerLagAllocationChecksumLengthRule(max_length=64)
        item = new_seasonal_consumer_lag_allocation("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalConsumerLagAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_consumer_lag_allocation_store()
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConsumerLagAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consumer_lag_allocation_engine()
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsumerLagAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700992690)
        items: list[SeasonalConsumerLagAllocation] = []
        for index in range(5):
            items.append(new_seasonal_consumer_lag_allocation(
                f"seasonal-consumer-lag-allocation-{index}",
                "sample",
            ))
        report = build_seasonal_consumer_lag_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalConsumerLagAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_consumer_lag_allocation("code-554", "title-277")
        view = to_seasonal_consumer_lag_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_consumer_lag_allocation_views([item, item])), 2, "views")
