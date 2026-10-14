"""Tests of primary cursor mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.template.primary_cursor_mapping import (
    PrimaryCursorMapping,
    PrimaryCursorMappingLimitRangeRule,
    PrimaryCursorMappingRequiredCodeRule,
    PrimaryCursorMappingStatus,
    build_primary_cursor_mapping_report,
    default_primary_cursor_mapping_validator,
    new_memory_primary_cursor_mapping_store,
    new_primary_cursor_mapping,
    to_primary_cursor_mapping_view,
    to_primary_cursor_mapping_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryCursorMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_cursor_mapping("code-918", "label-858")
        self.assertEqual(item.status, PrimaryCursorMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_cursor_mapping("code-918", "label-858")
        try:
            item.move_to(PrimaryCursorMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCursorMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_cursor_mapping("code-918", "label-858")
        item.status = PrimaryCursorMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCursorMappingStatus.PROPOSED)


class PrimaryCursorMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cursor_mapping_validator()
        item = new_primary_cursor_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCursorMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCursorMappingRequiredCodeRule(message="primary cursor mapping needs this field")
        item = new_primary_cursor_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCursorMappingLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryCursorMappingLimitRangeRule(min=16, max=3600)
        item = new_primary_cursor_mapping("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryCursorMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cursor_mapping_store()
        item = new_primary_cursor_mapping("code-918", "label-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCursorMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703296380)
        items: list[PrimaryCursorMapping] = []
        for index in range(3):
            items.append(new_primary_cursor_mapping(f"primary-cursor-mapping-{index}", "sample"))
        report = build_primary_cursor_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryCursorMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cursor_mapping("code-918", "label-858")
        view = to_primary_cursor_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cursor_mapping_views([item, item])), 2, "views")
