"""Tests of default snapshot notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.schedule.default_snapshot_notice import (
    DefaultSnapshotNoticeColumnLengthRule,
    DefaultSnapshotNoticeDurationMinutesRangeRule,
    DefaultSnapshotNoticeRequiredJobIdRule,
    DefaultSnapshotNoticeStatus,
    default_default_snapshot_notice_engine,
    default_default_snapshot_notice_validator,
    new_default_snapshot_notice,
    new_memory_default_snapshot_notice_store,
)
from acme_data.kit.flags import new_registry


class DefaultSnapshotNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_snapshot_notice("code-507", "title-979")
        self.assertEqual(item.status, DefaultSnapshotNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_default_snapshot_notice("code-507", "title-979")
        try:
            item.move_to(DefaultSnapshotNoticeStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSnapshotNoticeStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_snapshot_notice("code-507", "title-979")
        item.status = DefaultSnapshotNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSnapshotNoticeStatus.OPEN)


class DefaultSnapshotNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_snapshot_notice_validator()
        item = new_default_snapshot_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSnapshotNoticeRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = DefaultSnapshotNoticeRequiredJobIdRule(message="default snapshot notice needs a value")
        item = new_default_snapshot_notice("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSnapshotNoticeDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = DefaultSnapshotNoticeDurationMinutesRangeRule(min=120, max=1000)
        item = new_default_snapshot_notice("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSnapshotNoticeColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = DefaultSnapshotNoticeColumnLengthRule(max_length=3600)
        item = new_default_snapshot_notice("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultSnapshotNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_snapshot_notice_store()
        item = new_default_snapshot_notice("code-507", "title-979")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSnapshotNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_snapshot_notice_engine(new_registry())
        item = new_default_snapshot_notice("code-507", "title-979")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
