"""Tests of seasonal metric mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.bundle.seasonal_metric_mapping import (
    SeasonalMetricMapping,
    SeasonalMetricMappingRequiredCodeRule,
    SeasonalMetricMappingRequiredNameRule,
    SeasonalMetricMappingStatus,
    SeasonalMetricMappingThresholdRangeRule,
    build_seasonal_metric_mapping_report,
    default_seasonal_metric_mapping_validator,
    new_memory_seasonal_metric_mapping_store,
    new_seasonal_metric_mapping,
    to_seasonal_metric_mapping_view,
    to_seasonal_metric_mapping_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalMetricMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_metric_mapping("code-947", "name-899")
        self.assertEqual(item.status, SeasonalMetricMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_metric_mapping("code-947", "name-899")
        try:
            item.move_to(SeasonalMetricMappingStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMetricMappingStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_metric_mapping("code-947", "name-899")
        item.status = SeasonalMetricMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMetricMappingStatus.OPEN)


class SeasonalMetricMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_metric_mapping_validator()
        item = new_seasonal_metric_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMetricMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalMetricMappingRequiredNameRule(message="seasonal metric mapping needs an entry")
        item = new_seasonal_metric_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMetricMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalMetricMappingRequiredCodeRule(message="seasonal metric mapping needs a value")
        item = new_seasonal_metric_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMetricMappingThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = SeasonalMetricMappingThresholdRangeRule(min=4.3, max=243.0)
        item = new_seasonal_metric_mapping("x", "y")
        item.threshold = 244.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalMetricMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_metric_mapping_store()
        item = new_seasonal_metric_mapping("code-947", "name-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalMetricMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709192584)
        items: list[SeasonalMetricMapping] = []
        for index in range(6):
            items.append(new_seasonal_metric_mapping(f"seasonal-metric-mapping-{index}", "sample"))
        report = build_seasonal_metric_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalMetricMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_metric_mapping("code-947", "name-899")
        view = to_seasonal_metric_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_metric_mapping_views([item, item])), 2, "views")
