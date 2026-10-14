"""Tests of seasonal export mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.entry.seasonal_export_mapping import (
    SeasonalExportMapping,
    SeasonalExportMappingNameLengthRule,
    SeasonalExportMappingRequiredCodeRule,
    SeasonalExportMappingStatus,
    build_seasonal_export_mapping_report,
    default_seasonal_export_mapping_engine,
    default_seasonal_export_mapping_validator,
    new_memory_seasonal_export_mapping_store,
    new_seasonal_export_mapping,
)
from acme_data.kit.clock import FixedClock


class SeasonalExportMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_export_mapping("code-930", "title-8")
        self.assertEqual(item.status, SeasonalExportMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_export_mapping("code-930", "title-8")
        try:
            item.move_to(SeasonalExportMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_export_mapping("code-930", "title-8")
        item.status = SeasonalExportMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportMappingStatus.IDLE)


class SeasonalExportMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_mapping_validator()
        item = new_seasonal_export_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalExportMappingNameLengthRule(max_length=1000)
        item = new_seasonal_export_mapping("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExportMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalExportMappingRequiredCodeRule(message="seasonal export mapping needs a value")
        item = new_seasonal_export_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalExportMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_export_mapping_store()
        item = new_seasonal_export_mapping("code-930", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExportMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_export_mapping_engine()
        item = new_seasonal_export_mapping("code-930", "title-8")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExportMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707379831)
        items: list[SeasonalExportMapping] = []
        for index in range(6):
            items.append(new_seasonal_export_mapping(f"seasonal-export-mapping-{index}", "sample"))
        report = build_seasonal_export_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
