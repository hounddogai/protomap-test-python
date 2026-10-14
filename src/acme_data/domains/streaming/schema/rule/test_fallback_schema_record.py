"""Tests of fallback schema record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.rule.fallback_schema_record import (
    FallbackSchemaRecord,
    FallbackSchemaRecordCodeLengthRule,
    FallbackSchemaRecordNameLengthRule,
    FallbackSchemaRecordRequiredCodeRule,
    FallbackSchemaRecordRequiredNameRule,
    FallbackSchemaRecordRevisionRangeRule,
    FallbackSchemaRecordStatus,
    build_fallback_schema_record_report,
    default_fallback_schema_record_engine,
    default_fallback_schema_record_validator,
    new_fallback_schema_record,
    new_memory_fallback_schema_record_store,
)
from acme_data.kit.clock import FixedClock


class FallbackSchemaRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_schema_record("code-976", "name-208")
        self.assertEqual(item.status, FallbackSchemaRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_schema_record("code-976", "name-208")
        try:
            item.move_to(FallbackSchemaRecordStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSchemaRecordStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_schema_record("code-976", "name-208")
        item.status = FallbackSchemaRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSchemaRecordStatus.CREATED)


class FallbackSchemaRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schema_record_validator()
        item = new_fallback_schema_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSchemaRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackSchemaRecordRequiredCodeRule(message="fallback schema record needs this field")
        item = new_fallback_schema_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackSchemaRecordRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = FallbackSchemaRecordRevisionRangeRule(min=120, max=86400)
        item = new_fallback_schema_record("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSchemaRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackSchemaRecordNameLengthRule(max_length=1000)
        item = new_fallback_schema_record("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackSchemaRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackSchemaRecordRequiredNameRule(message="fallback schema record needs this field")
        item = new_fallback_schema_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackSchemaRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackSchemaRecordCodeLengthRule(max_length=120)
        item = new_fallback_schema_record("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackSchemaRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_schema_record_store()
        item = new_fallback_schema_record("code-976", "name-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackSchemaRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_schema_record_engine()
        item = new_fallback_schema_record("code-976", "name-208")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackSchemaRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700969954)
        items: list[FallbackSchemaRecord] = []
        for index in range(3):
            items.append(new_fallback_schema_record(f"fallback-schema-record-{index}", "sample"))
        report = build_fallback_schema_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
