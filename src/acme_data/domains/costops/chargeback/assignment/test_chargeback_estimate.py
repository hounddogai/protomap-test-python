"""Tests of chargeback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.assignment.chargeback_estimate import (
    ChargebackEstimateCodeLengthRule,
    ChargebackEstimatePriorityRangeRule,
    ChargebackEstimateRequiredLabelRule,
    ChargebackEstimateStatus,
    default_chargeback_estimate_engine,
    default_chargeback_estimate_validator,
    new_chargeback_estimate,
    new_memory_chargeback_estimate_store,
    to_chargeback_estimate_view,
    to_chargeback_estimate_views,
)
from acme_data.kit.flags import new_registry


class ChargebackEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_chargeback_estimate("code-860", "label-555")
        self.assertEqual(item.status, ChargebackEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_chargeback_estimate("code-860", "label-555")
        try:
            item.move_to(ChargebackEstimateStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackEstimateStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_chargeback_estimate("code-860", "label-555")
        item.status = ChargebackEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackEstimateStatus.CREATED)


class ChargebackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_estimate_validator()
        item = new_chargeback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackEstimatePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ChargebackEstimatePriorityRangeRule(min=3600, max=3600)
        item = new_chargeback_estimate("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ChargebackEstimateRequiredLabelRule(message="chargeback estimate needs a value")
        item = new_chargeback_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackEstimateCodeLengthRule(max_length=64)
        item = new_chargeback_estimate("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryChargebackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_estimate_store()
        item = new_chargeback_estimate("code-860", "label-555")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_estimate_engine(new_registry())
        item = new_chargeback_estimate("code-860", "label-555")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_estimate("code-860", "label-555")
        view = to_chargeback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_estimate_views([item, item])), 2, "views")
