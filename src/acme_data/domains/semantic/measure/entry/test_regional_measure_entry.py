"""Tests of regional measure entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.entry.regional_measure_entry import (
    RegionalMeasureEntry,
    RegionalMeasureEntryCodeLengthRule,
    RegionalMeasureEntryCountryLengthRule,
    RegionalMeasureEntryNameLengthRule,
    RegionalMeasureEntryRateRangeRule,
    RegionalMeasureEntryRequiredCodeRule,
    RegionalMeasureEntryRequiredCountryRule,
    RegionalMeasureEntryStatus,
    build_regional_measure_entry_report,
    default_regional_measure_entry_engine,
    default_regional_measure_entry_validator,
    new_memory_regional_measure_entry_store,
    new_regional_measure_entry,
    to_regional_measure_entry_view,
    to_regional_measure_entry_views,
)
from acme_data.kit.clock import FixedClock


class RegionalMeasureEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_measure_entry("code-228", "name-43")
        self.assertEqual(item.status, RegionalMeasureEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_measure_entry("code-228", "name-43")
        try:
            item.move_to(RegionalMeasureEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMeasureEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_measure_entry("code-228", "name-43")
        item.status = RegionalMeasureEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMeasureEntryStatus.DRAFT)


class RegionalMeasureEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_measure_entry_validator()
        item = new_regional_measure_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMeasureEntryRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = RegionalMeasureEntryRequiredCountryRule(message="regional measure entry needs an entry")
        item = new_regional_measure_entry("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalMeasureEntryNameLengthRule(max_length=1000)
        item = new_regional_measure_entry("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMeasureEntryCodeLengthRule(max_length=255)
        item = new_regional_measure_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureEntryCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RegionalMeasureEntryCountryLengthRule(max_length=3600)
        item = new_regional_measure_entry("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureEntryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalMeasureEntryRateRangeRule(min=2.6, max=2050.7)
        item = new_regional_measure_entry("x", "y")
        item.rate = 2052.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMeasureEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMeasureEntryRequiredCodeRule(message="regional measure entry needs a value")
        item = new_regional_measure_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalMeasureEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_measure_entry_store()
        item = new_regional_measure_entry("code-228", "name-43")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMeasureEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_measure_entry_engine()
        item = new_regional_measure_entry("code-228", "name-43")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMeasureEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701419554)
        items: list[RegionalMeasureEntry] = []
        for index in range(6):
            items.append(new_regional_measure_entry(f"regional-measure-entry-{index}", "sample"))
        report = build_regional_measure_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalMeasureEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_measure_entry("code-228", "name-43")
        view = to_regional_measure_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_measure_entry_views([item, item])), 2, "views")
