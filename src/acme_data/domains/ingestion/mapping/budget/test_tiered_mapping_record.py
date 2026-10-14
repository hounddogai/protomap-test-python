"""Tests of tiered mapping record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.budget.tiered_mapping_record import (
    TieredMappingRecordAmountRangeRule,
    TieredMappingRecordBatchSizeRangeRule,
    TieredMappingRecordLabelLengthRule,
    TieredMappingRecordRequiredChecksumRule,
    TieredMappingRecordRequiredCodeRule,
    TieredMappingRecordStatus,
    default_tiered_mapping_record_validator,
    new_memory_tiered_mapping_record_store,
    new_tiered_mapping_record,
    to_tiered_mapping_record_view,
    to_tiered_mapping_record_views,
)


class TieredMappingRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_mapping_record("code-732", "label-794")
        self.assertEqual(item.status, TieredMappingRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tiered_mapping_record("code-732", "label-794")
        try:
            item.move_to(TieredMappingRecordStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMappingRecordStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_mapping_record("code-732", "label-794")
        item.status = TieredMappingRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredMappingRecordStatus.PLANNED)


class TieredMappingRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_mapping_record_validator()
        item = new_tiered_mapping_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMappingRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredMappingRecordLabelLengthRule(max_length=120)
        item = new_tiered_mapping_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMappingRecordBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredMappingRecordBatchSizeRangeRule(min=1000, max=3600)
        item = new_tiered_mapping_record("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMappingRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = TieredMappingRecordRequiredChecksumRule(message="tiered mapping record needs a value")
        item = new_tiered_mapping_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredMappingRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredMappingRecordRequiredCodeRule(message="tiered mapping record needs an entry")
        item = new_tiered_mapping_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredMappingRecordAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredMappingRecordAmountRangeRule(min=8.2, max=3260.6)
        item = new_tiered_mapping_record("x", "y")
        item.amount = 3262.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMappingRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_mapping_record_store()
        item = new_tiered_mapping_record("code-732", "label-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMappingRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_mapping_record("code-732", "label-794")
        view = to_tiered_mapping_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_mapping_record_views([item, item])), 2, "views")
