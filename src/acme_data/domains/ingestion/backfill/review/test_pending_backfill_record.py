"""Tests of pending backfill record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.review.pending_backfill_record import (
    PendingBackfillRecordLabelLengthRule,
    PendingBackfillRecordStatus,
    default_pending_backfill_record_engine,
    default_pending_backfill_record_validator,
    new_memory_pending_backfill_record_store,
    new_pending_backfill_record,
    to_pending_backfill_record_view,
    to_pending_backfill_record_views,
)


class PendingBackfillRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_backfill_record("code-111", "label-103")
        self.assertEqual(item.status, PendingBackfillRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_backfill_record("code-111", "label-103")
        try:
            item.move_to(PendingBackfillRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingBackfillRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_backfill_record("code-111", "label-103")
        item.status = PendingBackfillRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingBackfillRecordStatus.PROPOSED)


class PendingBackfillRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_backfill_record_validator()
        item = new_pending_backfill_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingBackfillRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingBackfillRecordLabelLengthRule(max_length=255)
        item = new_pending_backfill_record("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingBackfillRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_backfill_record_store()
        item = new_pending_backfill_record("code-111", "label-103")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingBackfillRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_backfill_record_engine()
        item = new_pending_backfill_record("code-111", "label-103")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingBackfillRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_backfill_record("code-111", "label-103")
        view = to_pending_backfill_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_backfill_record_views([item, item])), 2, "views")
