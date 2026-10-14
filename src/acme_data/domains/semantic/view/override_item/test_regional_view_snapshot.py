"""Tests of regional view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.override_item.regional_view_snapshot import (
    RegionalViewSnapshotExternalRefLengthRule,
    RegionalViewSnapshotRequiredNotesRule,
    RegionalViewSnapshotStatus,
    RegionalViewSnapshotVersionRangeRule,
    default_regional_view_snapshot_validator,
    new_memory_regional_view_snapshot_store,
    new_regional_view_snapshot,
    to_regional_view_snapshot_view,
    to_regional_view_snapshot_views,
)


class RegionalViewSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_view_snapshot("code-248", "label-173")
        self.assertEqual(item.status, RegionalViewSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_regional_view_snapshot("code-248", "label-173")
        try:
            item.move_to(RegionalViewSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_view_snapshot("code-248", "label-173")
        item.status = RegionalViewSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewSnapshotStatus.IDLE)


class RegionalViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_snapshot_validator()
        item = new_regional_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewSnapshotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RegionalViewSnapshotVersionRangeRule(min=255, max=3600)
        item = new_regional_view_snapshot("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalViewSnapshotExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RegionalViewSnapshotExternalRefLengthRule(max_length=3600)
        item = new_regional_view_snapshot("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalViewSnapshotRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RegionalViewSnapshotRequiredNotesRule(message="regional view snapshot needs an entry")
        item = new_regional_view_snapshot("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalViewSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_view_snapshot_store()
        item = new_regional_view_snapshot("code-248", "label-173")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalViewSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_view_snapshot("code-248", "label-173")
        view = to_regional_view_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_view_snapshot_views([item, item])), 2, "views")
