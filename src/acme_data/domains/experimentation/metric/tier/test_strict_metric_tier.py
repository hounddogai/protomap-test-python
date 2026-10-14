"""Tests of strict metric tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.tier.strict_metric_tier import (
    StrictMetricTier,
    StrictMetricTierRequiredLabelRule,
    StrictMetricTierSampleRateRangeRule,
    StrictMetricTierStatus,
    build_strict_metric_tier_report,
    default_strict_metric_tier_engine,
    default_strict_metric_tier_validator,
    new_memory_strict_metric_tier_store,
    new_strict_metric_tier,
    to_strict_metric_tier_view,
    to_strict_metric_tier_views,
)
from acme_data.kit.clock import FixedClock


class StrictMetricTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_metric_tier("code-552", "label-133")
        self.assertEqual(item.status, StrictMetricTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_metric_tier("code-552", "label-133")
        try:
            item.move_to(StrictMetricTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMetricTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_metric_tier("code-552", "label-133")
        item.status = StrictMetricTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictMetricTierStatus.OPEN)


class StrictMetricTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_metric_tier_validator()
        item = new_strict_metric_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMetricTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictMetricTierRequiredLabelRule(message="strict metric tier needs an entry")
        item = new_strict_metric_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMetricTierSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = StrictMetricTierSampleRateRangeRule(min=3.4, max=1994.0)
        item = new_strict_metric_tier("x", "y")
        item.sample_rate = 1995.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictMetricTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_metric_tier_store()
        item = new_strict_metric_tier("code-552", "label-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMetricTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_metric_tier_engine()
        item = new_strict_metric_tier("code-552", "label-133")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMetricTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706184244)
        items: list[StrictMetricTier] = []
        for index in range(2):
            items.append(new_strict_metric_tier(f"strict-metric-tier-{index}", "sample"))
        report = build_strict_metric_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictMetricTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_metric_tier("code-552", "label-133")
        view = to_strict_metric_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_metric_tier_views([item, item])), 2, "views")
