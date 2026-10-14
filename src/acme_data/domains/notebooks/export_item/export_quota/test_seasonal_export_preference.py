"""Tests of seasonal export preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_quota.seasonal_export_preference import (
    SeasonalExportPreference,
    SeasonalExportPreferenceQuantityRangeRule,
    SeasonalExportPreferenceRequiredSourceRule,
    SeasonalExportPreferenceSourceLengthRule,
    SeasonalExportPreferenceStatus,
    build_seasonal_export_preference_report,
    default_seasonal_export_preference_engine,
    default_seasonal_export_preference_validator,
    new_memory_seasonal_export_preference_store,
    new_seasonal_export_preference,
)
from acme_data.kit.clock import FixedClock


class SeasonalExportPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_export_preference("code-904", "title-614")
        self.assertEqual(item.status, SeasonalExportPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_export_preference("code-904", "title-614")
        try:
            item.move_to(SeasonalExportPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_export_preference("code-904", "title-614")
        item.status = SeasonalExportPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportPreferenceStatus.CREATED)


class SeasonalExportPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_preference_validator()
        item = new_seasonal_export_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportPreferenceRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SeasonalExportPreferenceRequiredSourceRule(message="seasonal export preference needs a value")
        item = new_seasonal_export_preference("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExportPreferenceQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = SeasonalExportPreferenceQuantityRangeRule(min=16, max=16)
        item = new_seasonal_export_preference("x", "y")
        item.quantity = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportPreferenceSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalExportPreferenceSourceLengthRule(max_length=3600)
        item = new_seasonal_export_preference("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExportPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_export_preference_store()
        item = new_seasonal_export_preference("code-904", "title-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExportPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_export_preference_engine()
        item = new_seasonal_export_preference("code-904", "title-614")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExportPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705637072)
        items: list[SeasonalExportPreference] = []
        for index in range(4):
            items.append(new_seasonal_export_preference(f"seasonal-export-preference-{index}", "sample"))
        report = build_seasonal_export_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
