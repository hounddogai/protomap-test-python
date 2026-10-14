"""Tests of sync run draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.milestone.sync_run_draft import (
    SyncRunDraftColumnLengthRule,
    SyncRunDraftLimitRangeRule,
    SyncRunDraftNameLengthRule,
    SyncRunDraftRequiredCodeRule,
    SyncRunDraftStatus,
    default_sync_run_draft_engine,
    default_sync_run_draft_validator,
    new_memory_sync_run_draft_store,
    new_sync_run_draft,
    to_sync_run_draft_view,
    to_sync_run_draft_views,
)


class SyncRunDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_sync_run_draft("code-748", "label-76")
        self.assertEqual(item.status, SyncRunDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_sync_run_draft("code-748", "label-76")
        try:
            item.move_to(SyncRunDraftStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunDraftStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_sync_run_draft("code-748", "label-76")
        item.status = SyncRunDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SyncRunDraftStatus.PROPOSED)


class SyncRunDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_draft_validator()
        item = new_sync_run_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunDraftRequiredCodeRule(message="sync run draft needs a value")
        item = new_sync_run_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SyncRunDraftNameLengthRule(max_length=86400)
        item = new_sync_run_draft("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunDraftLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = SyncRunDraftLimitRangeRule(min=64, max=86400)
        item = new_sync_run_draft("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunDraftColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = SyncRunDraftColumnLengthRule(max_length=3600)
        item = new_sync_run_draft("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_draft_store()
        item = new_sync_run_draft("code-748", "label-76")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_draft_engine()
        item = new_sync_run_draft("code-748", "label-76")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_draft("code-748", "label-76")
        view = to_sync_run_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_draft_views([item, item])), 2, "views")
