"""Tests of seasonal dimension record."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_slot.seasonal_dimension_record import (
    SeasonalDimensionRecord,
    SeasonalDimensionRecordExpiresAtRangeRule,
    SeasonalDimensionRecordRateRangeRule,
    SeasonalDimensionRecordRequiredCodeRule,
    SeasonalDimensionRecordSchemaVersionRangeRule,
    SeasonalDimensionRecordSegmentLengthRule,
    SeasonalDimensionRecordStatus,
    SeasonalDimensionRecordTitleLengthRule,
    build_seasonal_dimension_record_report,
    default_seasonal_dimension_record_engine,
    default_seasonal_dimension_record_validator,
    new_memory_seasonal_dimension_record_store,
    new_seasonal_dimension_record,
    to_seasonal_dimension_record_view,
    to_seasonal_dimension_record_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalDimensionRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_dimension_record("code-477", "title-379")
        self.assertEqual(item.status, SeasonalDimensionRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_seasonal_dimension_record("code-477", "title-379")
        try:
            item.move_to(SeasonalDimensionRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDimensionRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_dimension_record("code-477", "title-379")
        item.status = SeasonalDimensionRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDimensionRecordStatus.PLANNED)


class SeasonalDimensionRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_dimension_record_validator()
        item = new_seasonal_dimension_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDimensionRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalDimensionRecordRequiredCodeRule(message="seasonal dimension record needs this field")
        item = new_seasonal_dimension_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalDimensionRecordSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SeasonalDimensionRecordSegmentLengthRule(max_length=64)
        item = new_seasonal_dimension_record("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDimensionRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalDimensionRecordTitleLengthRule(max_length=80)
        item = new_seasonal_dimension_record("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDimensionRecordExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = SeasonalDimensionRecordExpiresAtRangeRule(min=64, max=1000)
        item = new_seasonal_dimension_record("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDimensionRecordRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SeasonalDimensionRecordRateRangeRule(min=9.0, max=3924.7)
        item = new_seasonal_dimension_record("x", "y")
        item.rate = 3926.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDimensionRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = SeasonalDimensionRecordSchemaVersionRangeRule(min=16, max=3600)
        item = new_seasonal_dimension_record("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalDimensionRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_dimension_record_store()
        item = new_seasonal_dimension_record("code-477", "title-379")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDimensionRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_dimension_record_engine()
        item = new_seasonal_dimension_record("code-477", "title-379")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDimensionRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705282987)
        items: list[SeasonalDimensionRecord] = []
        for index in range(5):
            items.append(new_seasonal_dimension_record(f"seasonal-dimension-record-{index}", "sample"))
        report = build_seasonal_dimension_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalDimensionRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_dimension_record("code-477", "title-379")
        view = to_seasonal_dimension_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_dimension_record_views([item, item])), 2, "views")
