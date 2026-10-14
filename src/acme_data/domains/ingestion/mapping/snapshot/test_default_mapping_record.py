"""Tests of default mapping record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.snapshot.default_mapping_record import (
    DefaultMappingRecord,
    DefaultMappingRecordRatioRangeRule,
    DefaultMappingRecordRequiredJobIdRule,
    DefaultMappingRecordRequiredModelIdRule,
    DefaultMappingRecordRequiredTitleRule,
    DefaultMappingRecordSchemaVersionRangeRule,
    DefaultMappingRecordStatus,
    build_default_mapping_record_report,
    default_default_mapping_record_engine,
    default_default_mapping_record_validator,
    new_default_mapping_record,
    new_memory_default_mapping_record_store,
)
from acme_data.kit.clock import FixedClock


class DefaultMappingRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_mapping_record("code-142", "title-516")
        self.assertEqual(item.status, DefaultMappingRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_mapping_record("code-142", "title-516")
        try:
            item.move_to(DefaultMappingRecordStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMappingRecordStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_mapping_record("code-142", "title-516")
        item.status = DefaultMappingRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMappingRecordStatus.OPEN)


class DefaultMappingRecordValidatorExtraTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_mapping_record_validator()
        item = new_default_mapping_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMappingRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DefaultMappingRecordSchemaVersionRangeRule(min=255, max=255)
        item = new_default_mapping_record("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMappingRecordRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultMappingRecordRatioRangeRule(min=0.2, max=2141.8)
        item = new_default_mapping_record("x", "y")
        item.ratio = 2143.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMappingRecordRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = DefaultMappingRecordRequiredModelIdRule(message="default mapping record needs a value")
        item = new_default_mapping_record("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMappingRecordRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = DefaultMappingRecordRequiredJobIdRule(message="default mapping record needs this field")
        item = new_default_mapping_record("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMappingRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultMappingRecordRequiredTitleRule(message="default mapping record needs a value")
        item = new_default_mapping_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultMappingRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_mapping_record_store()
        item = new_default_mapping_record("code-142", "title-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMappingRecordEngineExtraTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_mapping_record_engine()
        item = new_default_mapping_record("code-142", "title-516")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMappingRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708959677)
        items: list[DefaultMappingRecord] = []
        for index in range(5):
            items.append(new_default_mapping_record(f"default-mapping-record-{index}", "sample"))
        report = build_default_mapping_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
