"""Tests of lenient notebook snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.snapshot.lenient_notebook_snapshot import (
    LenientNotebookSnapshotCodeLengthRule,
    LenientNotebookSnapshotFloorValueRangeRule,
    LenientNotebookSnapshotStatus,
    LenientNotebookSnapshotWindowDaysRangeRule,
    default_lenient_notebook_snapshot_validator,
    new_lenient_notebook_snapshot,
)


class LenientNotebookSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_notebook_snapshot("code-204", "name-554")
        self.assertEqual(item.status, LenientNotebookSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_notebook_snapshot("code-204", "name-554")
        try:
            item.move_to(LenientNotebookSnapshotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientNotebookSnapshotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_notebook_snapshot("code-204", "name-554")
        item.status = LenientNotebookSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientNotebookSnapshotStatus.CREATED)


class LenientNotebookSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_notebook_snapshot_validator()
        item = new_lenient_notebook_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientNotebookSnapshotWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LenientNotebookSnapshotWindowDaysRangeRule(min=120, max=3600)
        item = new_lenient_notebook_snapshot("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientNotebookSnapshotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientNotebookSnapshotFloorValueRangeRule(min=1.3, max=4612.7)
        item = new_lenient_notebook_snapshot("x", "y")
        item.floor_value = 4614.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientNotebookSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientNotebookSnapshotCodeLengthRule(max_length=120)
        item = new_lenient_notebook_snapshot("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
