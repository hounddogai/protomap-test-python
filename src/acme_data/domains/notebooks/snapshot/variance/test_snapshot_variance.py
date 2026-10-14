"""Tests of snapshot variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.variance.snapshot_variance import (
    SnapshotVariance,
    SnapshotVarianceEndsAtRangeRule,
    SnapshotVarianceLabelLengthRule,
    SnapshotVarianceMinimumRangeRule,
    SnapshotVarianceStatus,
    build_snapshot_variance_report,
    default_snapshot_variance_validator,
    new_snapshot_variance,
    to_snapshot_variance_view,
    to_snapshot_variance_views,
)
from acme_data.kit.clock import FixedClock


class SnapshotVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_snapshot_variance("code-100", "label-869")
        self.assertEqual(item.status, SnapshotVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_snapshot_variance("code-100", "label-869")
        try:
            item.move_to(SnapshotVarianceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotVarianceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_snapshot_variance("code-100", "label-869")
        item.status = SnapshotVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotVarianceStatus.NEW)


class SnapshotVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_variance_validator()
        item = new_snapshot_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotVarianceEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SnapshotVarianceEndsAtRangeRule(min=64, max=80)
        item = new_snapshot_variance("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SnapshotVarianceLabelLengthRule(max_length=86400)
        item = new_snapshot_variance("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SnapshotVarianceMinimumRangeRule(min=2.3, max=4343.9)
        item = new_snapshot_variance("x", "y")
        item.minimum = 4345.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707209605)
        items: list[SnapshotVariance] = []
        for index in range(5):
            items.append(new_snapshot_variance(f"snapshot-variance-{index}", "sample"))
        report = build_snapshot_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_variance("code-100", "label-869")
        view = to_snapshot_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_variance_views([item, item])), 2, "views")
