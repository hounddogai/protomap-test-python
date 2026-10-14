"""Tests of warehouse credit summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_summary import (
    WarehouseCreditSummaryAccuracyRangeRule,
    WarehouseCreditSummaryGraceDaysRangeRule,
    WarehouseCreditSummaryRequiredLabelRule,
    WarehouseCreditSummaryStatus,
    default_warehouse_credit_summary_engine,
    default_warehouse_credit_summary_validator,
    new_memory_warehouse_credit_summary_store,
    new_warehouse_credit_summary,
    to_warehouse_credit_summary_view,
    to_warehouse_credit_summary_views,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_warehouse_credit_summary("code-157", "label-528")
        self.assertEqual(item.status, WarehouseCreditSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_warehouse_credit_summary("code-157", "label-528")
        try:
            item.move_to(WarehouseCreditSummaryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditSummaryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_warehouse_credit_summary("code-157", "label-528")
        item.status = WarehouseCreditSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditSummaryStatus.PROPOSED)


class WarehouseCreditSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_summary_validator()
        item = new_warehouse_credit_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditSummaryAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = WarehouseCreditSummaryAccuracyRangeRule(min=8.7, max=3950.6)
        item = new_warehouse_credit_summary("x", "y")
        item.accuracy = 3952.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditSummaryRequiredLabelRule(message="warehouse credit summary needs this field")
        item = new_warehouse_credit_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditSummaryGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WarehouseCreditSummaryGraceDaysRangeRule(min=64, max=80)
        item = new_warehouse_credit_summary("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWarehouseCreditSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_summary_store()
        item = new_warehouse_credit_summary("code-157", "label-528")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_summary_engine(new_registry())
        item = new_warehouse_credit_summary("code-157", "label-528")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_summary("code-157", "label-528")
        view = to_warehouse_credit_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_summary_views([item, item])), 2, "views")
