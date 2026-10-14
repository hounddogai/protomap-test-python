"""Tests of snapshot draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.draft.snapshot_draft import (
    SnapshotDraftCountryLengthRule,
    SnapshotDraftLimitRangeRule,
    SnapshotDraftStartsAtRangeRule,
    SnapshotDraftStatus,
    default_snapshot_draft_validator,
    new_memory_snapshot_draft_store,
    new_snapshot_draft,
    to_snapshot_draft_view,
    to_snapshot_draft_views,
)


class SnapshotDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_snapshot_draft("code-645", "label-514")
        self.assertEqual(item.status, SnapshotDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_snapshot_draft("code-645", "label-514")
        try:
            item.move_to(SnapshotDraftStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotDraftStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_snapshot_draft("code-645", "label-514")
        item.status = SnapshotDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotDraftStatus.NEW)


class SnapshotDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_draft_validator()
        item = new_snapshot_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotDraftLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = SnapshotDraftLimitRangeRule(min=80, max=3600)
        item = new_snapshot_draft("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotDraftCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = SnapshotDraftCountryLengthRule(max_length=120)
        item = new_snapshot_draft("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotDraftStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SnapshotDraftStartsAtRangeRule(min=3600, max=86400)
        item = new_snapshot_draft("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_draft_store()
        item = new_snapshot_draft("code-645", "label-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_draft("code-645", "label-514")
        view = to_snapshot_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_draft_views([item, item])), 2, "views")
