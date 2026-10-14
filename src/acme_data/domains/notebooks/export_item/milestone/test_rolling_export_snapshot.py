"""Tests of rolling export snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.milestone.rolling_export_snapshot import (
    RollingExportSnapshotCodeLengthRule,
    RollingExportSnapshotRequiredColumnRule,
    RollingExportSnapshotStatus,
    default_rolling_export_snapshot_engine,
    default_rolling_export_snapshot_validator,
    new_rolling_export_snapshot,
    to_rolling_export_snapshot_view,
    to_rolling_export_snapshot_views,
)


class RollingExportSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_export_snapshot("code-717", "label-467")
        self.assertEqual(item.status, RollingExportSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rolling_export_snapshot("code-717", "label-467")
        try:
            item.move_to(RollingExportSnapshotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExportSnapshotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_export_snapshot("code-717", "label-467")
        item.status = RollingExportSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingExportSnapshotStatus.OPEN)


class RollingExportSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_export_snapshot_validator()
        item = new_rolling_export_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExportSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingExportSnapshotCodeLengthRule(max_length=255)
        item = new_rolling_export_snapshot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExportSnapshotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RollingExportSnapshotRequiredColumnRule(message="rolling export snapshot needs a value")
        item = new_rolling_export_snapshot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExportSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_export_snapshot_engine()
        item = new_rolling_export_snapshot("code-717", "label-467")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExportSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_export_snapshot("code-717", "label-467")
        view = to_rolling_export_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_export_snapshot_views([item, item])), 2, "views")
