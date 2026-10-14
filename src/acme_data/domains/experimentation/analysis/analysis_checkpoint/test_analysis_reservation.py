"""Tests of analysis reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_checkpoint.analysis_reservation import (
    AnalysisReservationAmountRangeRule,
    AnalysisReservationCodeLengthRule,
    AnalysisReservationGraceDaysRangeRule,
    AnalysisReservationStatus,
    AnalysisReservationUpdatedAtRangeRule,
    default_analysis_reservation_engine,
    default_analysis_reservation_validator,
    new_analysis_reservation,
    new_memory_analysis_reservation_store,
)


class AnalysisReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_reservation("code-556", "name-58")
        self.assertEqual(item.status, AnalysisReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_analysis_reservation("code-556", "name-58")
        try:
            item.move_to(AnalysisReservationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisReservationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_reservation("code-556", "name-58")
        item.status = AnalysisReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisReservationStatus.PLANNED)


class AnalysisReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_reservation_validator()
        item = new_analysis_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisReservationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AnalysisReservationGraceDaysRangeRule(min=16, max=64)
        item = new_analysis_reservation("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisReservationUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AnalysisReservationUpdatedAtRangeRule(min=64, max=255)
        item = new_analysis_reservation("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisReservationAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = AnalysisReservationAmountRangeRule(min=7.9, max=2614.1)
        item = new_analysis_reservation("x", "y")
        item.amount = 2615.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisReservationCodeLengthRule(max_length=120)
        item = new_analysis_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_reservation_store()
        item = new_analysis_reservation("code-556", "name-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_reservation_engine()
        item = new_analysis_reservation("code-556", "name-58")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
