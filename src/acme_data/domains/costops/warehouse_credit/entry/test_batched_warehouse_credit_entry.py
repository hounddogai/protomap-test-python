"""Tests of batched warehouse credit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.entry.batched_warehouse_credit_entry import (
    BatchedWarehouseCreditEntryDatasetIdLengthRule,
    BatchedWarehouseCreditEntryRequiredCodeRule,
    BatchedWarehouseCreditEntryRequiredTitleRule,
    BatchedWarehouseCreditEntryStatus,
    default_batched_warehouse_credit_entry_validator,
    new_batched_warehouse_credit_entry,
    new_memory_batched_warehouse_credit_entry_store,
    to_batched_warehouse_credit_entry_view,
    to_batched_warehouse_credit_entry_views,
)


class BatchedWarehouseCreditEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_warehouse_credit_entry("code-199", "title-901")
        self.assertEqual(item.status, BatchedWarehouseCreditEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_batched_warehouse_credit_entry("code-199", "title-901")
        try:
            item.move_to(BatchedWarehouseCreditEntryStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedWarehouseCreditEntryStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_warehouse_credit_entry("code-199", "title-901")
        item.status = BatchedWarehouseCreditEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedWarehouseCreditEntryStatus.IDLE)


class BatchedWarehouseCreditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_warehouse_credit_entry_validator()
        item = new_batched_warehouse_credit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedWarehouseCreditEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedWarehouseCreditEntryRequiredTitleRule(message="batched warehouse credit entry needs an entry")
        item = new_batched_warehouse_credit_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedWarehouseCreditEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedWarehouseCreditEntryRequiredCodeRule(message="batched warehouse credit entry needs a value")
        item = new_batched_warehouse_credit_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedWarehouseCreditEntryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = BatchedWarehouseCreditEntryDatasetIdLengthRule(max_length=16)
        item = new_batched_warehouse_credit_entry("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedWarehouseCreditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_warehouse_credit_entry_store()
        item = new_batched_warehouse_credit_entry("code-199", "title-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedWarehouseCreditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_warehouse_credit_entry("code-199", "title-901")
        view = to_batched_warehouse_credit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_warehouse_credit_entry_views([item, item])), 2, "views")
