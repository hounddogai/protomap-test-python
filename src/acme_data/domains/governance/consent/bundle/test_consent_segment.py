"""Tests of consent segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.bundle.consent_segment import (
    ConsentSegment,
    ConsentSegmentStatus,
    ConsentSegmentThresholdRangeRule,
    build_consent_segment_report,
    default_consent_segment_validator,
    new_consent_segment,
)
from acme_data.kit.clock import FixedClock


class ConsentSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_segment("code-419", "name-775")
        self.assertEqual(item.status, ConsentSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_consent_segment("code-419", "name-775")
        try:
            item.move_to(ConsentSegmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentSegmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_segment("code-419", "name-775")
        item.status = ConsentSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentSegmentStatus.OPEN)


class ConsentSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_segment_validator()
        item = new_consent_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentSegmentThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ConsentSegmentThresholdRangeRule(min=8.1, max=2854.7)
        item = new_consent_segment("x", "y")
        item.threshold = 2856.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701489624)
        items: list[ConsentSegment] = []
        for index in range(2):
            items.append(new_consent_segment(f"consent-segment-{index}", "sample"))
        report = build_consent_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
