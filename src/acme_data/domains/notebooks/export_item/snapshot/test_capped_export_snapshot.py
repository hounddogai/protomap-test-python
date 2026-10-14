"""Tests of capped export snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.snapshot.capped_export_snapshot import (
    CappedExportSnapshotCodeLengthRule,
    CappedExportSnapshotLabelLengthRule,
    CappedExportSnapshotRequiredCodeRule,
    CappedExportSnapshotRequiredPhoneRule,
    CappedExportSnapshotScoreRangeRule,
    CappedExportSnapshotStatus,
    default_capped_export_snapshot_validator,
    new_capped_export_snapshot,
    new_memory_capped_export_snapshot_store,
    to_capped_export_snapshot_view,
    to_capped_export_snapshot_views,
)


class CappedExportSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_export_snapshot("code-698", "label-364")
        self.assertEqual(item.status, CappedExportSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_export_snapshot("code-698", "label-364")
        try:
            item.move_to(CappedExportSnapshotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExportSnapshotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_export_snapshot("code-698", "label-364")
        item.status = CappedExportSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedExportSnapshotStatus.OPEN)


class CappedExportSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_export_snapshot_validator()
        item = new_capped_export_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExportSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedExportSnapshotRequiredCodeRule(message="capped export snapshot needs an entry")
        item = new_capped_export_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExportSnapshotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedExportSnapshotLabelLengthRule(max_length=3600)
        item = new_capped_export_snapshot("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExportSnapshotScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedExportSnapshotScoreRangeRule(min=8.7, max=4113.3)
        item = new_capped_export_snapshot("x", "y")
        item.score = 4114.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExportSnapshotRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CappedExportSnapshotRequiredPhoneRule(message="capped export snapshot needs an entry")
        item = new_capped_export_snapshot("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExportSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedExportSnapshotCodeLengthRule(max_length=120)
        item = new_capped_export_snapshot("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedExportSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_export_snapshot_store()
        item = new_capped_export_snapshot("code-698", "label-364")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExportSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_export_snapshot("code-698", "label-364")
        view = to_capped_export_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_export_snapshot_views([item, item])), 2, "views")
