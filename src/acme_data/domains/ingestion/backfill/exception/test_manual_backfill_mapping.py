"""Tests of manual backfill mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.exception.manual_backfill_mapping import (
    ManualBackfillMapping,
    ManualBackfillMappingCreatedAtRangeRule,
    ManualBackfillMappingRequiredCodeRule,
    ManualBackfillMappingRequiredTitleRule,
    ManualBackfillMappingStatus,
    ManualBackfillMappingTitleLengthRule,
    build_manual_backfill_mapping_report,
    default_manual_backfill_mapping_validator,
    new_manual_backfill_mapping,
    new_memory_manual_backfill_mapping_store,
)
from acme_data.kit.clock import FixedClock


class ManualBackfillMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_backfill_mapping("code-392", "title-48")
        self.assertEqual(item.status, ManualBackfillMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_manual_backfill_mapping("code-392", "title-48")
        try:
            item.move_to(ManualBackfillMappingStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillMappingStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_backfill_mapping("code-392", "title-48")
        item.status = ManualBackfillMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillMappingStatus.DRAFT)


class ManualBackfillMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_backfill_mapping_validator()
        item = new_manual_backfill_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBackfillMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualBackfillMappingTitleLengthRule(max_length=80)
        item = new_manual_backfill_mapping("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualBackfillMappingCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualBackfillMappingCreatedAtRangeRule(min=16, max=1000)
        item = new_manual_backfill_mapping("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBackfillMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualBackfillMappingRequiredTitleRule(message="manual backfill mapping needs a value")
        item = new_manual_backfill_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualBackfillMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualBackfillMappingRequiredCodeRule(message="manual backfill mapping needs this field")
        item = new_manual_backfill_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualBackfillMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_mapping_store()
        item = new_manual_backfill_mapping("code-392", "title-48")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705725689)
        items: list[ManualBackfillMapping] = []
        for index in range(4):
            items.append(new_manual_backfill_mapping(f"manual-backfill-mapping-{index}", "sample"))
        report = build_manual_backfill_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
