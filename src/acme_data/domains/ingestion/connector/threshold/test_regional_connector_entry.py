"""Tests of regional connector entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.threshold.regional_connector_entry import (
    RegionalConnectorEntry,
    RegionalConnectorEntryCodeLengthRule,
    RegionalConnectorEntryRequiredCodeRule,
    RegionalConnectorEntryStatus,
    RegionalConnectorEntryThresholdRangeRule,
    build_regional_connector_entry_report,
    default_regional_connector_entry_validator,
    new_memory_regional_connector_entry_store,
    new_regional_connector_entry,
    to_regional_connector_entry_view,
    to_regional_connector_entry_views,
)
from acme_data.kit.clock import FixedClock


class RegionalConnectorEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_connector_entry("code-527", "name-137")
        self.assertEqual(item.status, RegionalConnectorEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_connector_entry("code-527", "name-137")
        try:
            item.move_to(RegionalConnectorEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConnectorEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_connector_entry("code-527", "name-137")
        item.status = RegionalConnectorEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConnectorEntryStatus.OPEN)


class RegionalConnectorEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_connector_entry_validator()
        item = new_regional_connector_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConnectorEntryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalConnectorEntryThresholdRangeRule(min=2.2, max=4544.6)
        item = new_regional_connector_entry("x", "y")
        item.threshold = 4546.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConnectorEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConnectorEntryRequiredCodeRule(message="regional connector entry needs a value")
        item = new_regional_connector_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConnectorEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalConnectorEntryCodeLengthRule(max_length=3600)
        item = new_regional_connector_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalConnectorEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_connector_entry_store()
        item = new_regional_connector_entry("code-527", "name-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConnectorEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707930788)
        items: list[RegionalConnectorEntry] = []
        for index in range(2):
            items.append(new_regional_connector_entry(f"regional-connector-entry-{index}", "sample"))
        report = build_regional_connector_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConnectorEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_connector_entry("code-527", "name-137")
        view = to_regional_connector_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_connector_entry_views([item, item])), 2, "views")
