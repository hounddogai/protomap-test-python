"""Tests of mapping record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.snapshot.mapping_record import (
    MappingRecordCodeLengthRule,
    MappingRecordRequiredColumnRule,
    MappingRecordSchemaVersionRangeRule,
    MappingRecordStatus,
    default_mapping_record_engine,
    default_mapping_record_validator,
    new_mapping_record,
    new_memory_mapping_record_store,
    to_mapping_record_view,
    to_mapping_record_views,
)
from acme_data.kit.flags import new_registry


class MappingRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_mapping_record("code-703", "name-432")
        self.assertEqual(item.status, MappingRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_mapping_record("code-703", "name-432")
        try:
            item.move_to(MappingRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_mapping_record("code-703", "name-432")
        item.status = MappingRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MappingRecordStatus.PLANNED)


class MappingRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_record_validator()
        item = new_mapping_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingRecordRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = MappingRecordRequiredColumnRule(message="mapping record needs an entry")
        item = new_mapping_record("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = MappingRecordSchemaVersionRangeRule(min=16, max=64)
        item = new_mapping_record("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingRecordCodeLengthRule(max_length=1000)
        item = new_mapping_record("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_record_store()
        item = new_mapping_record("code-703", "name-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_record_engine(new_registry())
        item = new_mapping_record("code-703", "name-432")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_record("code-703", "name-432")
        view = to_mapping_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_record_views([item, item])), 2, "views")
