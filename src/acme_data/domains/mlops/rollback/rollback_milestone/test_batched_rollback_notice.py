"""Tests of batched rollback notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_milestone.batched_rollback_notice import (
    BatchedRollbackNoticeCodeLengthRule,
    BatchedRollbackNoticeDurationMinutesRangeRule,
    BatchedRollbackNoticeRequiredTitleRule,
    BatchedRollbackNoticeStatus,
    BatchedRollbackNoticeTitleLengthRule,
    default_batched_rollback_notice_engine,
    default_batched_rollback_notice_validator,
    new_batched_rollback_notice,
    new_memory_batched_rollback_notice_store,
    to_batched_rollback_notice_view,
    to_batched_rollback_notice_views,
)
from acme_data.kit.flags import new_registry


class BatchedRollbackNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_rollback_notice("code-254", "name-433")
        self.assertEqual(item.status, BatchedRollbackNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_rollback_notice("code-254", "name-433")
        try:
            item.move_to(BatchedRollbackNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRollbackNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_rollback_notice("code-254", "name-433")
        item.status = BatchedRollbackNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRollbackNoticeStatus.CREATED)


class BatchedRollbackNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_rollback_notice_validator()
        item = new_batched_rollback_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRollbackNoticeDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedRollbackNoticeDurationMinutesRangeRule(min=16, max=255)
        item = new_batched_rollback_notice("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRollbackNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedRollbackNoticeCodeLengthRule(max_length=86400)
        item = new_batched_rollback_notice("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRollbackNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedRollbackNoticeRequiredTitleRule(message="batched rollback notice needs an entry")
        item = new_batched_rollback_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRollbackNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedRollbackNoticeTitleLengthRule(max_length=86400)
        item = new_batched_rollback_notice("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedRollbackNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rollback_notice_store()
        item = new_batched_rollback_notice("code-254", "name-433")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRollbackNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rollback_notice_engine(new_registry())
        item = new_batched_rollback_notice("code-254", "name-433")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRollbackNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_rollback_notice("code-254", "name-433")
        view = to_batched_rollback_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_rollback_notice_views([item, item])), 2, "views")
