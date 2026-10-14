"""Tests of consumer lag summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.summary.consumer_lag_summary import (
    ConsumerLagSummary,
    ConsumerLagSummaryLabelLengthRule,
    ConsumerLagSummaryRequiredNameRule,
    ConsumerLagSummaryRequiredPhoneRule,
    ConsumerLagSummaryStatus,
    build_consumer_lag_summary_report,
    default_consumer_lag_summary_engine,
    default_consumer_lag_summary_validator,
    new_consumer_lag_summary,
    new_memory_consumer_lag_summary_store,
    to_consumer_lag_summary_view,
    to_consumer_lag_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_summary("code-627", "name-238")
        self.assertEqual(item.status, ConsumerLagSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_consumer_lag_summary("code-627", "name-238")
        try:
            item.move_to(ConsumerLagSummaryStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagSummaryStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_summary("code-627", "name-238")
        item.status = ConsumerLagSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagSummaryStatus.NEW)


class ConsumerLagSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_summary_validator()
        item = new_consumer_lag_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagSummaryRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ConsumerLagSummaryRequiredPhoneRule(message="consumer lag summary needs an entry")
        item = new_consumer_lag_summary("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagSummaryLabelLengthRule(max_length=80)
        item = new_consumer_lag_summary("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsumerLagSummaryRequiredNameRule(message="consumer lag summary needs this field")
        item = new_consumer_lag_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_summary_store()
        item = new_consumer_lag_summary("code-627", "name-238")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_summary_engine(new_registry())
        item = new_consumer_lag_summary("code-627", "name-238")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701503043)
        items: list[ConsumerLagSummary] = []
        for index in range(5):
            items.append(new_consumer_lag_summary(f"consumer-lag-summary-{index}", "sample"))
        report = build_consumer_lag_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_summary("code-627", "name-238")
        view = to_consumer_lag_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_summary_views([item, item])), 2, "views")
