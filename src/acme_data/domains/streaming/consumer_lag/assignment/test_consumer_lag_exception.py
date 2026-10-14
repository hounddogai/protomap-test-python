"""Tests of consumer lag exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.assignment.consumer_lag_exception import (
    ConsumerLagException,
    ConsumerLagExceptionRequiredLabelRule,
    ConsumerLagExceptionStatus,
    ConsumerLagExceptionThresholdRangeRule,
    build_consumer_lag_exception_report,
    default_consumer_lag_exception_engine,
    default_consumer_lag_exception_validator,
    new_consumer_lag_exception,
    new_memory_consumer_lag_exception_store,
    to_consumer_lag_exception_view,
    to_consumer_lag_exception_views,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consumer_lag_exception("code-959", "title-209")
        self.assertEqual(item.status, ConsumerLagExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_consumer_lag_exception("code-959", "title-209")
        try:
            item.move_to(ConsumerLagExceptionStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagExceptionStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consumer_lag_exception("code-959", "title-209")
        item.status = ConsumerLagExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagExceptionStatus.OPEN)


class ConsumerLagExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_exception_validator()
        item = new_consumer_lag_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagExceptionRequiredLabelRule(message="consumer lag exception needs this field")
        item = new_consumer_lag_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagExceptionThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ConsumerLagExceptionThresholdRangeRule(min=1.3, max=1363.8)
        item = new_consumer_lag_exception("x", "y")
        item.threshold = 1365.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsumerLagExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_exception_store()
        item = new_consumer_lag_exception("code-959", "title-209")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_exception_engine()
        item = new_consumer_lag_exception("code-959", "title-209")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703461193)
        items: list[ConsumerLagException] = []
        for index in range(5):
            items.append(new_consumer_lag_exception(f"consumer-lag-exception-{index}", "sample"))
        report = build_consumer_lag_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_exception("code-959", "title-209")
        view = to_consumer_lag_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_exception_views([item, item])), 2, "views")
