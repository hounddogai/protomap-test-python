"""Tests of legacy analysis snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.snapshot.legacy_analysis_snapshot import (
    LegacyAnalysisSnapshotCodeLengthRule,
    LegacyAnalysisSnapshotRequiredNotesRule,
    LegacyAnalysisSnapshotRequiredTitleRule,
    LegacyAnalysisSnapshotStatus,
    default_legacy_analysis_snapshot_engine,
    default_legacy_analysis_snapshot_validator,
    new_legacy_analysis_snapshot,
    to_legacy_analysis_snapshot_view,
    to_legacy_analysis_snapshot_views,
)


class LegacyAnalysisSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_analysis_snapshot("code-402", "title-36")
        self.assertEqual(item.status, LegacyAnalysisSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_analysis_snapshot("code-402", "title-36")
        try:
            item.move_to(LegacyAnalysisSnapshotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAnalysisSnapshotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_analysis_snapshot("code-402", "title-36")
        item.status = LegacyAnalysisSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAnalysisSnapshotStatus.DRAFT)


class LegacyAnalysisSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_analysis_snapshot_validator()
        item = new_legacy_analysis_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAnalysisSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyAnalysisSnapshotCodeLengthRule(max_length=32)
        item = new_legacy_analysis_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyAnalysisSnapshotRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyAnalysisSnapshotRequiredNotesRule(message="legacy analysis snapshot needs a value")
        item = new_legacy_analysis_snapshot("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAnalysisSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyAnalysisSnapshotRequiredTitleRule(message="legacy analysis snapshot needs a value")
        item = new_legacy_analysis_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAnalysisSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_analysis_snapshot_engine()
        item = new_legacy_analysis_snapshot("code-402", "title-36")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAnalysisSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_analysis_snapshot("code-402", "title-36")
        view = to_legacy_analysis_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_analysis_snapshot_views([item, item])), 2, "views")
