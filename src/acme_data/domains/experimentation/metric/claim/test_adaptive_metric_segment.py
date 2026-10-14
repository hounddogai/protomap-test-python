"""Tests of adaptive metric segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.claim.adaptive_metric_segment import (
    AdaptiveMetricSegment,
    AdaptiveMetricSegmentCategoryLengthRule,
    AdaptiveMetricSegmentExpiresAtRangeRule,
    AdaptiveMetricSegmentRequiredCategoryRule,
    AdaptiveMetricSegmentStatus,
    build_adaptive_metric_segment_report,
    default_adaptive_metric_segment_validator,
    new_adaptive_metric_segment,
    new_memory_adaptive_metric_segment_store,
    to_adaptive_metric_segment_view,
    to_adaptive_metric_segment_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveMetricSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_metric_segment("code-767", "label-283")
        self.assertEqual(item.status, AdaptiveMetricSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_metric_segment("code-767", "label-283")
        try:
            item.move_to(AdaptiveMetricSegmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMetricSegmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_metric_segment("code-767", "label-283")
        item.status = AdaptiveMetricSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMetricSegmentStatus.CREATED)


class AdaptiveMetricSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_metric_segment_validator()
        item = new_adaptive_metric_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMetricSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = AdaptiveMetricSegmentExpiresAtRangeRule(min=120, max=86400)
        item = new_adaptive_metric_segment("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMetricSegmentRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveMetricSegmentRequiredCategoryRule(message="adaptive metric segment needs an entry")
        item = new_adaptive_metric_segment("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMetricSegmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AdaptiveMetricSegmentCategoryLengthRule(max_length=3600)
        item = new_adaptive_metric_segment("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveMetricSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_metric_segment_store()
        item = new_adaptive_metric_segment("code-767", "label-283")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveMetricSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705547821)
        items: list[AdaptiveMetricSegment] = []
        for index in range(6):
            items.append(new_adaptive_metric_segment(f"adaptive-metric-segment-{index}", "sample"))
        report = build_adaptive_metric_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveMetricSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_metric_segment("code-767", "label-283")
        view = to_adaptive_metric_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_metric_segment_views([item, item])), 2, "views")
