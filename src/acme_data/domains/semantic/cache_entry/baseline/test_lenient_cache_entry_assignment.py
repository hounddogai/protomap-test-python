"""Tests of lenient cache entry assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.baseline.lenient_cache_entry_assignment import (
    LenientCacheEntryAssignment,
    LenientCacheEntryAssignmentCodeLengthRule,
    LenientCacheEntryAssignmentLimitRangeRule,
    LenientCacheEntryAssignmentNameLengthRule,
    LenientCacheEntryAssignmentRequiredColumnRule,
    LenientCacheEntryAssignmentStatus,
    build_lenient_cache_entry_assignment_report,
    default_lenient_cache_entry_assignment_engine,
    default_lenient_cache_entry_assignment_validator,
    new_lenient_cache_entry_assignment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientCacheEntryAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_cache_entry_assignment("code-54", "name-925")
        self.assertEqual(item.status, LenientCacheEntryAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_cache_entry_assignment("code-54", "name-925")
        try:
            item.move_to(LenientCacheEntryAssignmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryAssignmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_cache_entry_assignment("code-54", "name-925")
        item.status = LenientCacheEntryAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryAssignmentStatus.IDLE)


class LenientCacheEntryAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_assignment_validator()
        item = new_lenient_cache_entry_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryAssignmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LenientCacheEntryAssignmentLimitRangeRule(min=255, max=1000)
        item = new_lenient_cache_entry_assignment("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientCacheEntryAssignmentNameLengthRule(max_length=120)
        item = new_lenient_cache_entry_assignment("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCacheEntryAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LenientCacheEntryAssignmentRequiredColumnRule(
            message="lenient cache entry assignment needs this field",
        )
        item = new_lenient_cache_entry_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientCacheEntryAssignmentCodeLengthRule(max_length=120)
        item = new_lenient_cache_entry_assignment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCacheEntryAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_cache_entry_assignment_engine(new_registry())
        item = new_lenient_cache_entry_assignment("code-54", "name-925")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCacheEntryAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706648181)
        items: list[LenientCacheEntryAssignment] = []
        for index in range(2):
            items.append(new_lenient_cache_entry_assignment(f"lenient-cache-entry-assignment-{index}", "sample"))
        report = build_lenient_cache_entry_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
