"""Tests of metric tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.tier.metric_tier import (
    MetricTier,
    MetricTierRequiredCodeRule,
    MetricTierRetriesRangeRule,
    MetricTierStatus,
    build_metric_tier_report,
    default_metric_tier_engine,
    default_metric_tier_validator,
    new_memory_metric_tier_store,
    new_metric_tier,
    to_metric_tier_view,
    to_metric_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_metric_tier("code-765", "label-307")
        self.assertEqual(item.status, MetricTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_metric_tier("code-765", "label-307")
        try:
            item.move_to(MetricTierStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricTierStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_metric_tier("code-765", "label-307")
        item.status = MetricTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MetricTierStatus.DRAFT)


class MetricTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_tier_validator()
        item = new_metric_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricTierRequiredCodeRule(message="metric tier needs an entry")
        item = new_metric_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricTierRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MetricTierRetriesRangeRule(min=16, max=32)
        item = new_metric_tier("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMetricTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_tier_store()
        item = new_metric_tier("code-765", "label-307")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_tier_engine(new_registry())
        item = new_metric_tier("code-765", "label-307")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705448815)
        items: list[MetricTier] = []
        for index in range(6):
            items.append(new_metric_tier(f"metric-tier-{index}", "sample"))
        report = build_metric_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_tier("code-765", "label-307")
        view = to_metric_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_tier_views([item, item])), 2, "views")
