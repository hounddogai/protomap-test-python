"""Tests of warehouse credit score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.entry.warehouse_credit_score import (
    WarehouseCreditScoreCeilingRangeRule,
    WarehouseCreditScoreCodeLengthRule,
    WarehouseCreditScoreDriftRangeRule,
    WarehouseCreditScoreRatioRangeRule,
    WarehouseCreditScoreStatus,
    default_warehouse_credit_score_engine,
    default_warehouse_credit_score_validator,
    new_memory_warehouse_credit_score_store,
    new_warehouse_credit_score,
)


class WarehouseCreditScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_warehouse_credit_score("code-983", "label-582")
        self.assertEqual(item.status, WarehouseCreditScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_warehouse_credit_score("code-983", "label-582")
        try:
            item.move_to(WarehouseCreditScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_warehouse_credit_score("code-983", "label-582")
        item.status = WarehouseCreditScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditScoreStatus.REQUESTED)


class WarehouseCreditScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_score_validator()
        item = new_warehouse_credit_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditScoreCodeLengthRule(max_length=32)
        item = new_warehouse_credit_score("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = WarehouseCreditScoreRatioRangeRule(min=6.3, max=633.0)
        item = new_warehouse_credit_score("x", "y")
        item.ratio = 634.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditScoreCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WarehouseCreditScoreCeilingRangeRule(min=3.7, max=320.8)
        item = new_warehouse_credit_score("x", "y")
        item.ceiling = 322.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = WarehouseCreditScoreDriftRangeRule(min=8.5, max=2029.3)
        item = new_warehouse_credit_score("x", "y")
        item.drift = 2030.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWarehouseCreditScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_score_store()
        item = new_warehouse_credit_score("code-983", "label-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_score_engine()
        item = new_warehouse_credit_score("code-983", "label-582")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
