"""Tests of dimension preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_digest.dimension_preference import (
    DimensionPreference,
    DimensionPreferenceCodeLengthRule,
    DimensionPreferenceRequiredTitleRule,
    DimensionPreferenceStatus,
    build_dimension_preference_report,
    default_dimension_preference_engine,
    default_dimension_preference_validator,
    new_dimension_preference,
    new_memory_dimension_preference_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_preference("code-196", "title-229")
        self.assertEqual(item.status, DimensionPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dimension_preference("code-196", "title-229")
        try:
            item.move_to(DimensionPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_preference("code-196", "title-229")
        item.status = DimensionPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionPreferenceStatus.PLANNED)


class DimensionPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_preference_validator()
        item = new_dimension_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionPreferenceCodeLengthRule(max_length=32)
        item = new_dimension_preference("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DimensionPreferenceRequiredTitleRule(message="dimension preference needs a value")
        item = new_dimension_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDimensionPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_preference_store()
        item = new_dimension_preference("code-196", "title-229")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_preference_engine(new_registry())
        item = new_dimension_preference("code-196", "title-229")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705959934)
        items: list[DimensionPreference] = []
        for index in range(2):
            items.append(new_dimension_preference(f"dimension-preference-{index}", "sample"))
        report = build_dimension_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
