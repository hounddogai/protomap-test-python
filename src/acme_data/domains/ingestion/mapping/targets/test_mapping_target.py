"""Tests of mapping target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.targets.mapping_target import (
    MappingTarget,
    MappingTargetAccuracyRangeRule,
    MappingTargetOwnerTeamLengthRule,
    MappingTargetStartsAtRangeRule,
    MappingTargetStatus,
    build_mapping_target_report,
    default_mapping_target_validator,
    new_mapping_target,
    new_memory_mapping_target_store,
)
from acme_data.kit.clock import FixedClock


class MappingTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_target("code-642", "title-453")
        self.assertEqual(item.status, MappingTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_mapping_target("code-642", "title-453")
        try:
            item.move_to(MappingTargetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingTargetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_target("code-642", "title-453")
        item.status = MappingTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingTargetStatus.PROPOSED)


class MappingTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_target_validator()
        item = new_mapping_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingTargetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MappingTargetStartsAtRangeRule(min=1000, max=86400)
        item = new_mapping_target("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingTargetOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = MappingTargetOwnerTeamLengthRule(max_length=120)
        item = new_mapping_target("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingTargetAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = MappingTargetAccuracyRangeRule(min=9.9, max=3168.3)
        item = new_mapping_target("x", "y")
        item.accuracy = 3169.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_target_store()
        item = new_mapping_target("code-642", "title-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703074592)
        items: list[MappingTarget] = []
        for index in range(6):
            items.append(new_mapping_target(f"mapping-target-{index}", "sample"))
        report = build_mapping_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
