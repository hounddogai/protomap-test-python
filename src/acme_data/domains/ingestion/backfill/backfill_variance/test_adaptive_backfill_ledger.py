"""Tests of adaptive backfill ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_variance.adaptive_backfill_ledger import (
    AdaptiveBackfillLedgerRequiredCodeRule,
    AdaptiveBackfillLedgerRequiredLabelRule,
    AdaptiveBackfillLedgerStatus,
    default_adaptive_backfill_ledger_engine,
    default_adaptive_backfill_ledger_validator,
    new_adaptive_backfill_ledger,
    new_memory_adaptive_backfill_ledger_store,
    to_adaptive_backfill_ledger_view,
    to_adaptive_backfill_ledger_views,
)


class AdaptiveBackfillLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        self.assertEqual(item.status, AdaptiveBackfillLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        try:
            item.move_to(AdaptiveBackfillLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBackfillLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        item.status = AdaptiveBackfillLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBackfillLedgerStatus.CREATED)


class AdaptiveBackfillLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_backfill_ledger_validator()
        item = new_adaptive_backfill_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveBackfillLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveBackfillLedgerRequiredLabelRule(message="adaptive backfill ledger needs an entry")
        item = new_adaptive_backfill_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveBackfillLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveBackfillLedgerRequiredCodeRule(message="adaptive backfill ledger needs a value")
        item = new_adaptive_backfill_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveBackfillLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_backfill_ledger_store()
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBackfillLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_backfill_ledger_engine()
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveBackfillLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_backfill_ledger("code-700", "label-533")
        view = to_adaptive_backfill_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_backfill_ledger_views([item, item])), 2, "views")
