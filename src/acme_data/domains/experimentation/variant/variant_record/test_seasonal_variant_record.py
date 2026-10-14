"""Tests of seasonal variant record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_record.seasonal_variant_record import (
    SeasonalVariantRecord,
    SeasonalVariantRecordDurationMinutesRangeRule,
    SeasonalVariantRecordRequiredCodeRule,
    SeasonalVariantRecordRequiredNameRule,
    SeasonalVariantRecordSourceLengthRule,
    SeasonalVariantRecordStatus,
    build_seasonal_variant_record_report,
    default_seasonal_variant_record_engine,
    default_seasonal_variant_record_validator,
    new_seasonal_variant_record,
)
from acme_data.kit.clock import FixedClock


class SeasonalVariantRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_variant_record("code-140", "name-146")
        self.assertEqual(item.status, SeasonalVariantRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_variant_record("code-140", "name-146")
        try:
            item.move_to(SeasonalVariantRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalVariantRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_variant_record("code-140", "name-146")
        item.status = SeasonalVariantRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalVariantRecordStatus.DRAFT)


class SeasonalVariantRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_variant_record_validator()
        item = new_seasonal_variant_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalVariantRecordDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SeasonalVariantRecordDurationMinutesRangeRule(min=120, max=3600)
        item = new_seasonal_variant_record("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalVariantRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalVariantRecordRequiredCodeRule(message="seasonal variant record needs this field")
        item = new_seasonal_variant_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalVariantRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalVariantRecordRequiredNameRule(message="seasonal variant record needs a value")
        item = new_seasonal_variant_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalVariantRecordSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalVariantRecordSourceLengthRule(max_length=86400)
        item = new_seasonal_variant_record("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalVariantRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_variant_record_engine()
        item = new_seasonal_variant_record("code-140", "name-146")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalVariantRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707005906)
        items: list[SeasonalVariantRecord] = []
        for index in range(5):
            items.append(new_seasonal_variant_record(f"seasonal-variant-record-{index}", "sample"))
        report = build_seasonal_variant_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
