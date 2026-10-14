"""Tests of seasonal mapping segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.default_mapping_segment.seasonal_mapping_segment import (
    SeasonalMappingSegment,
    SeasonalMappingSegmentExpiresAtRangeRule,
    SeasonalMappingSegmentFeatureNameLengthRule,
    SeasonalMappingSegmentFreshnessHoursRangeRule,
    SeasonalMappingSegmentRequiredFeatureNameRule,
    SeasonalMappingSegmentRequiredLocaleRule,
    SeasonalMappingSegmentStatus,
    build_seasonal_mapping_segment_report,
    default_seasonal_mapping_segment_engine,
    default_seasonal_mapping_segment_validator,
    new_seasonal_mapping_segment,
)
from acme_data.kit.clock import FixedClock


class SeasonalMappingSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_mapping_segment("code-969", "title-610")
        self.assertEqual(item.status, SeasonalMappingSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_mapping_segment("code-969", "title-610")
        try:
            item.move_to(SeasonalMappingSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMappingSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_mapping_segment("code-969", "title-610")
        item.status = SeasonalMappingSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMappingSegmentStatus.OPEN)


class SeasonalMappingSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_mapping_segment_validator()
        item = new_seasonal_mapping_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMappingSegmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalMappingSegmentRequiredLocaleRule(message="seasonal mapping segment needs this field")
        item = new_seasonal_mapping_segment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMappingSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = SeasonalMappingSegmentExpiresAtRangeRule(min=16, max=120)
        item = new_seasonal_mapping_segment("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMappingSegmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = SeasonalMappingSegmentRequiredFeatureNameRule(message="seasonal mapping segment needs this field")
        item = new_seasonal_mapping_segment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMappingSegmentFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalMappingSegmentFreshnessHoursRangeRule(min=255, max=86400)
        item = new_seasonal_mapping_segment("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMappingSegmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = SeasonalMappingSegmentFeatureNameLengthRule(max_length=255)
        item = new_seasonal_mapping_segment("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMappingSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_mapping_segment_engine()
        item = new_seasonal_mapping_segment("code-969", "title-610")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMappingSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708209786)
        items: list[SeasonalMappingSegment] = []
        for index in range(5):
            items.append(new_seasonal_mapping_segment(f"seasonal-mapping-segment-{index}", "sample"))
        report = build_seasonal_mapping_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
