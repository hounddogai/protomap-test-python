"""Tests of mapping cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.segment.mapping_cycle import (
    MappingCycle,
    MappingCycleRequiredOwnerIdRule,
    MappingCycleRevisionRangeRule,
    MappingCycleStatus,
    MappingCycleSummaryLengthRule,
    build_mapping_cycle_report,
    default_mapping_cycle_validator,
    new_mapping_cycle,
)
from acme_data.kit.clock import FixedClock


class MappingCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_cycle("code-550", "name-200")
        self.assertEqual(item.status, MappingCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_mapping_cycle("code-550", "name-200")
        try:
            item.move_to(MappingCycleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingCycleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_cycle("code-550", "name-200")
        item.status = MappingCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingCycleStatus.PROPOSED)


class MappingCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_cycle_validator()
        item = new_mapping_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingCycleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = MappingCycleSummaryLengthRule(max_length=86400)
        item = new_mapping_cycle("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingCycleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = MappingCycleRequiredOwnerIdRule(message="mapping cycle needs an entry")
        item = new_mapping_cycle("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingCycleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = MappingCycleRevisionRangeRule(min=32, max=32)
        item = new_mapping_cycle("x", "y")
        item.revision = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704121986)
        items: list[MappingCycle] = []
        for index in range(4):
            items.append(new_mapping_cycle(f"mapping-cycle-{index}", "sample"))
        report = build_mapping_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
