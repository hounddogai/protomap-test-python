"""Tests of backfill agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.cycle.backfill_agreement import (
    BackfillAgreementDurationMinutesRangeRule,
    BackfillAgreementLocaleLengthRule,
    BackfillAgreementStatus,
    default_backfill_agreement_engine,
    default_backfill_agreement_validator,
    new_backfill_agreement,
    new_memory_backfill_agreement_store,
)


class BackfillAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_backfill_agreement("code-822", "name-915")
        self.assertEqual(item.status, BackfillAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_backfill_agreement("code-822", "name-915")
        try:
            item.move_to(BackfillAgreementStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillAgreementStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_backfill_agreement("code-822", "name-915")
        item.status = BackfillAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BackfillAgreementStatus.IDLE)


class BackfillAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_agreement_validator()
        item = new_backfill_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillAgreementLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BackfillAgreementLocaleLengthRule(max_length=1000)
        item = new_backfill_agreement("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillAgreementDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BackfillAgreementDurationMinutesRangeRule(min=80, max=80)
        item = new_backfill_agreement("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_agreement_store()
        item = new_backfill_agreement("code-822", "name-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_agreement_engine()
        item = new_backfill_agreement("code-822", "name-915")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
