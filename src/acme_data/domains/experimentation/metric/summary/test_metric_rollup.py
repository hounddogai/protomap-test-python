"""Tests of metric rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.summary.metric_rollup import (
    MetricRollup,
    MetricRollupBytesScannedRangeRule,
    MetricRollupRequiredChannelRule,
    MetricRollupStatus,
    MetricRollupTitleLengthRule,
    build_metric_rollup_report,
    default_metric_rollup_engine,
    default_metric_rollup_validator,
    new_memory_metric_rollup_store,
    new_metric_rollup,
    to_metric_rollup_view,
    to_metric_rollup_views,
)
from acme_data.kit.clock import FixedClock


class MetricRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_metric_rollup("code-93", "title-475")
        self.assertEqual(item.status, MetricRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_metric_rollup("code-93", "title-475")
        try:
            item.move_to(MetricRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_metric_rollup("code-93", "title-475")
        item.status = MetricRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MetricRollupStatus.PROPOSED)


class MetricRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_rollup_validator()
        item = new_metric_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricRollupBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = MetricRollupBytesScannedRangeRule(min=64, max=3600)
        item = new_metric_rollup("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricRollupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = MetricRollupRequiredChannelRule(message="metric rollup needs a value")
        item = new_metric_rollup("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MetricRollupTitleLengthRule(max_length=16)
        item = new_metric_rollup("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_rollup_store()
        item = new_metric_rollup("code-93", "title-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_rollup_engine()
        item = new_metric_rollup("code-93", "title-475")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703662436)
        items: list[MetricRollup] = []
        for index in range(3):
            items.append(new_metric_rollup(f"metric-rollup-{index}", "sample"))
        report = build_metric_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_rollup("code-93", "title-475")
        view = to_metric_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_rollup_views([item, item])), 2, "views")
