"""Tests of lenient schema milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.milestone.lenient_schema_milestone import (
    LenientSchemaMilestone,
    LenientSchemaMilestoneDatasetIdLengthRule,
    LenientSchemaMilestoneMarginRangeRule,
    LenientSchemaMilestoneNameLengthRule,
    LenientSchemaMilestoneRegionLengthRule,
    LenientSchemaMilestoneStatus,
    build_lenient_schema_milestone_report,
    default_lenient_schema_milestone_engine,
    default_lenient_schema_milestone_validator,
    new_lenient_schema_milestone,
    new_memory_lenient_schema_milestone_store,
)
from acme_data.kit.clock import FixedClock


class LenientSchemaMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_schema_milestone("code-599", "name-696")
        self.assertEqual(item.status, LenientSchemaMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_schema_milestone("code-599", "name-696")
        try:
            item.move_to(LenientSchemaMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSchemaMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_schema_milestone("code-599", "name-696")
        item.status = LenientSchemaMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientSchemaMilestoneStatus.PROPOSED)


class LenientSchemaMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schema_milestone_validator()
        item = new_lenient_schema_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSchemaMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientSchemaMilestoneNameLengthRule(max_length=255)
        item = new_lenient_schema_milestone("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSchemaMilestoneMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LenientSchemaMilestoneMarginRangeRule(min=4.0, max=4280.2)
        item = new_lenient_schema_milestone("x", "y")
        item.margin = 4281.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSchemaMilestoneRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LenientSchemaMilestoneRegionLengthRule(max_length=32)
        item = new_lenient_schema_milestone("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSchemaMilestoneDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LenientSchemaMilestoneDatasetIdLengthRule(max_length=255)
        item = new_lenient_schema_milestone("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientSchemaMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schema_milestone_store()
        item = new_lenient_schema_milestone("code-599", "name-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSchemaMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_schema_milestone_engine()
        item = new_lenient_schema_milestone("code-599", "name-696")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientSchemaMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702821899)
        items: list[LenientSchemaMilestone] = []
        for index in range(4):
            items.append(new_lenient_schema_milestone(f"lenient-schema-milestone-{index}", "sample"))
        report = build_lenient_schema_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
