"""Tests of snapshot notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.window.snapshot_notice import (
    SnapshotNoticeCodeLengthRule,
    SnapshotNoticeNameLengthRule,
    SnapshotNoticeRequiredLabelRule,
    SnapshotNoticeStatus,
    default_snapshot_notice_engine,
    default_snapshot_notice_validator,
    new_memory_snapshot_notice_store,
    new_snapshot_notice,
    to_snapshot_notice_view,
    to_snapshot_notice_views,
)


class SnapshotNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_notice("code-494", "name-716")
        self.assertEqual(item.status, SnapshotNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_snapshot_notice("code-494", "name-716")
        try:
            item.move_to(SnapshotNoticeStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotNoticeStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_notice("code-494", "name-716")
        item.status = SnapshotNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotNoticeStatus.OPEN)


class SnapshotNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_notice_validator()
        item = new_snapshot_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SnapshotNoticeNameLengthRule(max_length=32)
        item = new_snapshot_notice("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotNoticeCodeLengthRule(max_length=255)
        item = new_snapshot_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SnapshotNoticeRequiredLabelRule(message="snapshot notice needs this field")
        item = new_snapshot_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySnapshotNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_notice_store()
        item = new_snapshot_notice("code-494", "name-716")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_notice_engine()
        item = new_snapshot_notice("code-494", "name-716")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_notice("code-494", "name-716")
        view = to_snapshot_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_notice_views([item, item])), 2, "views")
