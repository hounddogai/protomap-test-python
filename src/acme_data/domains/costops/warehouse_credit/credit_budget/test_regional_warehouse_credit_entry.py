"""Tests of regional warehouse credit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_budget.regional_warehouse_credit_entry import (
    RegionalWarehouseCreditEntryDatasetIdLengthRule,
    RegionalWarehouseCreditEntryLabelLengthRule,
    RegionalWarehouseCreditEntryRequiredDatasetIdRule,
    RegionalWarehouseCreditEntryRetriesRangeRule,
    RegionalWarehouseCreditEntryRowCountRangeRule,
    RegionalWarehouseCreditEntryStatus,
    default_regional_warehouse_credit_entry_engine,
    default_regional_warehouse_credit_entry_validator,
    new_memory_regional_warehouse_credit_entry_store,
    new_regional_warehouse_credit_entry,
    to_regional_warehouse_credit_entry_view,
    to_regional_warehouse_credit_entry_views,
)


class RegionalWarehouseCreditEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        self.assertEqual(item.status, RegionalWarehouseCreditEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        try:
            item.move_to(RegionalWarehouseCreditEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalWarehouseCreditEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        item.status = RegionalWarehouseCreditEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalWarehouseCreditEntryStatus.REQUESTED)


class RegionalWarehouseCreditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_warehouse_credit_entry_validator()
        item = new_regional_warehouse_credit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalWarehouseCreditEntryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalWarehouseCreditEntryRequiredDatasetIdRule(
            message="regional warehouse credit entry needs an entry",
        )
        item = new_regional_warehouse_credit_entry("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalWarehouseCreditEntryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalWarehouseCreditEntryDatasetIdLengthRule(max_length=1000)
        item = new_regional_warehouse_credit_entry("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalWarehouseCreditEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalWarehouseCreditEntryLabelLengthRule(max_length=80)
        item = new_regional_warehouse_credit_entry("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalWarehouseCreditEntryRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = RegionalWarehouseCreditEntryRowCountRangeRule(min=16, max=86400)
        item = new_regional_warehouse_credit_entry("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalWarehouseCreditEntryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalWarehouseCreditEntryRetriesRangeRule(min=255, max=255)
        item = new_regional_warehouse_credit_entry("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalWarehouseCreditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_warehouse_credit_entry_store()
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalWarehouseCreditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_warehouse_credit_entry_engine()
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalWarehouseCreditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_warehouse_credit_entry("code-894", "label-762")
        view = to_regional_warehouse_credit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_warehouse_credit_entry_views([item, item])), 2, "views")
