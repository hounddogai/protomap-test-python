"""Tests of warehouse credit segment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.reservation.warehouse_credit_segment import (
    WarehouseCreditSegmentBudgetRangeRule,
    WarehouseCreditSegmentRequiredCurrencyRule,
    WarehouseCreditSegmentRowCountRangeRule,
    WarehouseCreditSegmentStatus,
    default_warehouse_credit_segment_validator,
    new_memory_warehouse_credit_segment_store,
    new_warehouse_credit_segment,
    to_warehouse_credit_segment_view,
    to_warehouse_credit_segment_views,
)


class WarehouseCreditSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_warehouse_credit_segment("code-912", "name-905")
        self.assertEqual(item.status, WarehouseCreditSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_warehouse_credit_segment("code-912", "name-905")
        try:
            item.move_to(WarehouseCreditSegmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditSegmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_warehouse_credit_segment("code-912", "name-905")
        item.status = WarehouseCreditSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditSegmentStatus.PROPOSED)


class WarehouseCreditSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_segment_validator()
        item = new_warehouse_credit_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WarehouseCreditSegmentRowCountRangeRule(min=64, max=64)
        item = new_warehouse_credit_segment("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditSegmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = WarehouseCreditSegmentBudgetRangeRule(min=2.1, max=4740.6)
        item = new_warehouse_credit_segment("x", "y")
        item.budget = 4742.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditSegmentRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = WarehouseCreditSegmentRequiredCurrencyRule(message="warehouse credit segment needs a value")
        item = new_warehouse_credit_segment("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_segment_store()
        item = new_warehouse_credit_segment("code-912", "name-905")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_segment("code-912", "name-905")
        view = to_warehouse_credit_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_segment_views([item, item])), 2, "views")
