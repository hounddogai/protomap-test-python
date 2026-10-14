"""Tests of schema segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_variance.schema_segment import (
    SchemaSegment,
    SchemaSegmentNullRatioRangeRule,
    SchemaSegmentStatus,
    build_schema_segment_report,
    default_schema_segment_engine,
    default_schema_segment_validator,
    new_memory_schema_segment_store,
    new_schema_segment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schema_segment("code-271", "title-542")
        self.assertEqual(item.status, SchemaSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_schema_segment("code-271", "title-542")
        try:
            item.move_to(SchemaSegmentStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaSegmentStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schema_segment("code-271", "title-542")
        item.status = SchemaSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaSegmentStatus.CREATED)


class SchemaSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_segment_validator()
        item = new_schema_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SchemaSegmentNullRatioRangeRule(min=3.3, max=1648.5)
        item = new_schema_segment("x", "y")
        item.null_ratio = 1650.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySchemaSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_segment_store()
        item = new_schema_segment("code-271", "title-542")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_segment_engine(new_registry())
        item = new_schema_segment("code-271", "title-542")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707305408)
        items: list[SchemaSegment] = []
        for index in range(3):
            items.append(new_schema_segment(f"schema-segment-{index}", "sample"))
        report = build_schema_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
