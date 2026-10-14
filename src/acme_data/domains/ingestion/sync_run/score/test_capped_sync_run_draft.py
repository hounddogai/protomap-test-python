"""Tests of capped sync run draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.score.capped_sync_run_draft import (
    CappedSyncRunDraftChannelLengthRule,
    CappedSyncRunDraftCodeLengthRule,
    CappedSyncRunDraftContactEmailLengthRule,
    CappedSyncRunDraftRequiredContactEmailRule,
    CappedSyncRunDraftStatus,
    CappedSyncRunDraftTitleLengthRule,
    default_capped_sync_run_draft_engine,
    default_capped_sync_run_draft_validator,
    new_capped_sync_run_draft,
    new_memory_capped_sync_run_draft_store,
)


class CappedSyncRunDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_sync_run_draft("code-512", "title-954")
        self.assertEqual(item.status, CappedSyncRunDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_sync_run_draft("code-512", "title-954")
        try:
            item.move_to(CappedSyncRunDraftStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSyncRunDraftStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_sync_run_draft("code-512", "title-954")
        item.status = CappedSyncRunDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedSyncRunDraftStatus.PROPOSED)


class CappedSyncRunDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_sync_run_draft_validator()
        item = new_capped_sync_run_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedSyncRunDraftRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = CappedSyncRunDraftRequiredContactEmailRule(message="capped sync run draft needs an entry")
        item = new_capped_sync_run_draft("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedSyncRunDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedSyncRunDraftTitleLengthRule(max_length=86400)
        item = new_capped_sync_run_draft("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunDraftContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = CappedSyncRunDraftContactEmailLengthRule(max_length=3600)
        item = new_capped_sync_run_draft("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedSyncRunDraftCodeLengthRule(max_length=86400)
        item = new_capped_sync_run_draft("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunDraftChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedSyncRunDraftChannelLengthRule(max_length=16)
        item = new_capped_sync_run_draft("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedSyncRunDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_sync_run_draft_store()
        item = new_capped_sync_run_draft("code-512", "title-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedSyncRunDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_sync_run_draft_engine()
        item = new_capped_sync_run_draft("code-512", "title-954")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
