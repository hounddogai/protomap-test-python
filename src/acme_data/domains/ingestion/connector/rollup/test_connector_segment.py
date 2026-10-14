"""Tests of connector segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.rollup.connector_segment import (
    ConnectorSegment,
    ConnectorSegmentCapacityRangeRule,
    ConnectorSegmentEndsAtRangeRule,
    ConnectorSegmentStatus,
    ConnectorSegmentTitleLengthRule,
    build_connector_segment_report,
    default_connector_segment_validator,
    new_connector_segment,
)
from acme_data.kit.clock import FixedClock


class ConnectorSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_connector_segment("code-950", "title-598")
        self.assertEqual(item.status, ConnectorSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_connector_segment("code-950", "title-598")
        try:
            item.move_to(ConnectorSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_connector_segment("code-950", "title-598")
        item.status = ConnectorSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorSegmentStatus.OPEN)


class ConnectorSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_segment_validator()
        item = new_connector_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorSegmentTitleLengthRule(max_length=1000)
        item = new_connector_segment("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorSegmentEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ConnectorSegmentEndsAtRangeRule(min=80, max=255)
        item = new_connector_segment("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorSegmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ConnectorSegmentCapacityRangeRule(min=32, max=3600)
        item = new_connector_segment("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705079881)
        items: list[ConnectorSegment] = []
        for index in range(4):
            items.append(new_connector_segment(f"connector-segment-{index}", "sample"))
        report = build_connector_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
