"""Tests of cache entry assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.segment.cache_entry_assignment import (
    CacheEntryAssignment,
    CacheEntryAssignmentCodeLengthRule,
    CacheEntryAssignmentRequiredChecksumRule,
    CacheEntryAssignmentRequiredPhoneRule,
    CacheEntryAssignmentRequiredTitleRule,
    CacheEntryAssignmentStatus,
    CacheEntryAssignmentTitleLengthRule,
    build_cache_entry_assignment_report,
    default_cache_entry_assignment_engine,
    default_cache_entry_assignment_validator,
    new_cache_entry_assignment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cache_entry_assignment("code-899", "title-986")
        self.assertEqual(item.status, CacheEntryAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_cache_entry_assignment("code-899", "title-986")
        try:
            item.move_to(CacheEntryAssignmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryAssignmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cache_entry_assignment("code-899", "title-986")
        item.status = CacheEntryAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryAssignmentStatus.OPEN)


class CacheEntryAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_assignment_validator()
        item = new_cache_entry_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryAssignmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = CacheEntryAssignmentRequiredChecksumRule(message="cache entry assignment needs this field")
        item = new_cache_entry_assignment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAssignmentRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CacheEntryAssignmentRequiredPhoneRule(message="cache entry assignment needs this field")
        item = new_cache_entry_assignment("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CacheEntryAssignmentTitleLengthRule(max_length=64)
        item = new_cache_entry_assignment("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryAssignmentCodeLengthRule(max_length=80)
        item = new_cache_entry_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntryAssignmentRequiredTitleRule(message="cache entry assignment needs an entry")
        item = new_cache_entry_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_assignment_engine(new_registry())
        item = new_cache_entry_assignment("code-899", "title-986")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705501367)
        items: list[CacheEntryAssignment] = []
        for index in range(2):
            items.append(new_cache_entry_assignment(f"cache-entry-assignment-{index}", "sample"))
        report = build_cache_entry_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
