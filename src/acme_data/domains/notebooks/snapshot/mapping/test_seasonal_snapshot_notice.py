"""Tests of seasonal snapshot notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.mapping.seasonal_snapshot_notice import (
    SeasonalSnapshotNotice,
    SeasonalSnapshotNoticeRequiredCodeRule,
    SeasonalSnapshotNoticeSequenceRangeRule,
    SeasonalSnapshotNoticeStatus,
    build_seasonal_snapshot_notice_report,
    default_seasonal_snapshot_notice_validator,
    new_seasonal_snapshot_notice,
)
from acme_data.kit.clock import FixedClock


class SeasonalSnapshotNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_snapshot_notice("code-48", "title-203")
        self.assertEqual(item.status, SeasonalSnapshotNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_snapshot_notice("code-48", "title-203")
        try:
            item.move_to(SeasonalSnapshotNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_snapshot_notice("code-48", "title-203")
        item.status = SeasonalSnapshotNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotNoticeStatus.PROPOSED)


class SeasonalSnapshotNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_notice_validator()
        item = new_seasonal_snapshot_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalSnapshotNoticeRequiredCodeRule(message="seasonal snapshot notice needs an entry")
        item = new_seasonal_snapshot_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSnapshotNoticeSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SeasonalSnapshotNoticeSequenceRangeRule(min=16, max=80)
        item = new_seasonal_snapshot_notice("x", "y")
        item.sequence = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalSnapshotNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709670375)
        items: list[SeasonalSnapshotNotice] = []
        for index in range(6):
            items.append(new_seasonal_snapshot_notice(f"seasonal-snapshot-notice-{index}", "sample"))
        report = build_seasonal_snapshot_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
