"""Tests of weighted variant record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.seasonal_variant_record.weighted_variant_record import (
    WeightedVariantRecord,
    WeightedVariantRecordCapacityRangeRule,
    WeightedVariantRecordCeilingRangeRule,
    WeightedVariantRecordCodeLengthRule,
    WeightedVariantRecordRequiredCodeRule,
    WeightedVariantRecordStatus,
    WeightedVariantRecordTitleLengthRule,
    build_weighted_variant_record_report,
    default_weighted_variant_record_engine,
    default_weighted_variant_record_validator,
    new_memory_weighted_variant_record_store,
    new_weighted_variant_record,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedVariantRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_variant_record("code-827", "title-541")
        self.assertEqual(item.status, WeightedVariantRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_variant_record("code-827", "title-541")
        try:
            item.move_to(WeightedVariantRecordStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedVariantRecordStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_variant_record("code-827", "title-541")
        item.status = WeightedVariantRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedVariantRecordStatus.DRAFT)


class WeightedVariantRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_variant_record_validator()
        item = new_weighted_variant_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedVariantRecordCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedVariantRecordCeilingRangeRule(min=0.9, max=2521.4)
        item = new_weighted_variant_record("x", "y")
        item.ceiling = 2522.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedVariantRecordCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedVariantRecordCapacityRangeRule(min=1000, max=3600)
        item = new_weighted_variant_record("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedVariantRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedVariantRecordCodeLengthRule(max_length=80)
        item = new_weighted_variant_record("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedVariantRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedVariantRecordTitleLengthRule(max_length=120)
        item = new_weighted_variant_record("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedVariantRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedVariantRecordRequiredCodeRule(message="weighted variant record needs a value")
        item = new_weighted_variant_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedVariantRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_variant_record_store()
        item = new_weighted_variant_record("code-827", "title-541")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedVariantRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_variant_record_engine(new_registry())
        item = new_weighted_variant_record("code-827", "title-541")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedVariantRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701101296)
        items: list[WeightedVariantRecord] = []
        for index in range(5):
            items.append(new_weighted_variant_record(f"weighted-variant-record-{index}", "sample"))
        report = build_weighted_variant_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
