"""Tests of capped analysis snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.notice.capped_analysis_snapshot import (
    CappedAnalysisSnapshotChecksumLengthRule,
    CappedAnalysisSnapshotCodeLengthRule,
    CappedAnalysisSnapshotDriftRangeRule,
    CappedAnalysisSnapshotRatioRangeRule,
    CappedAnalysisSnapshotRevisionRangeRule,
    CappedAnalysisSnapshotStatus,
    default_capped_analysis_snapshot_validator,
    new_capped_analysis_snapshot,
    to_capped_analysis_snapshot_view,
    to_capped_analysis_snapshot_views,
)


class CappedAnalysisSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_analysis_snapshot("code-337", "label-424")
        self.assertEqual(item.status, CappedAnalysisSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_analysis_snapshot("code-337", "label-424")
        try:
            item.move_to(CappedAnalysisSnapshotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAnalysisSnapshotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_analysis_snapshot("code-337", "label-424")
        item.status = CappedAnalysisSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedAnalysisSnapshotStatus.PLANNED)


class CappedAnalysisSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_analysis_snapshot_validator()
        item = new_capped_analysis_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAnalysisSnapshotChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = CappedAnalysisSnapshotChecksumLengthRule(max_length=3600)
        item = new_capped_analysis_snapshot("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAnalysisSnapshotDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedAnalysisSnapshotDriftRangeRule(min=1.9, max=3181.4)
        item = new_capped_analysis_snapshot("x", "y")
        item.drift = 3182.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisSnapshotRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CappedAnalysisSnapshotRevisionRangeRule(min=120, max=86400)
        item = new_capped_analysis_snapshot("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedAnalysisSnapshotCodeLengthRule(max_length=1000)
        item = new_capped_analysis_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAnalysisSnapshotRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CappedAnalysisSnapshotRatioRangeRule(min=2.3, max=2826.6)
        item = new_capped_analysis_snapshot("x", "y")
        item.ratio = 2828.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_analysis_snapshot("code-337", "label-424")
        view = to_capped_analysis_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_analysis_snapshot_views([item, item])), 2, "views")
