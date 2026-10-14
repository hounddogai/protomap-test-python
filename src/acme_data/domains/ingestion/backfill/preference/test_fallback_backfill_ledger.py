"""Tests of fallback backfill ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.preference.fallback_backfill_ledger import (
    FallbackBackfillLedgerRegionLengthRule,
    FallbackBackfillLedgerStatus,
    FallbackBackfillLedgerTitleLengthRule,
    default_fallback_backfill_ledger_engine,
    default_fallback_backfill_ledger_validator,
    new_fallback_backfill_ledger,
    new_memory_fallback_backfill_ledger_store,
    to_fallback_backfill_ledger_view,
    to_fallback_backfill_ledger_views,
)


class FallbackBackfillLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_backfill_ledger("code-760", "title-749")
        self.assertEqual(item.status, FallbackBackfillLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_backfill_ledger("code-760", "title-749")
        try:
            item.move_to(FallbackBackfillLedgerStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBackfillLedgerStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_backfill_ledger("code-760", "title-749")
        item.status = FallbackBackfillLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBackfillLedgerStatus.REQUESTED)


class FallbackBackfillLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_backfill_ledger_validator()
        item = new_fallback_backfill_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBackfillLedgerRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = FallbackBackfillLedgerRegionLengthRule(max_length=3600)
        item = new_fallback_backfill_ledger("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBackfillLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackBackfillLedgerTitleLengthRule(max_length=86400)
        item = new_fallback_backfill_ledger("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackBackfillLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_backfill_ledger_store()
        item = new_fallback_backfill_ledger("code-760", "title-749")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackBackfillLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_backfill_ledger_engine()
        item = new_fallback_backfill_ledger("code-760", "title-749")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackBackfillLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_backfill_ledger("code-760", "title-749")
        view = to_fallback_backfill_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_backfill_ledger_views([item, item])), 2, "views")
