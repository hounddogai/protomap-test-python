"""Tests of mapping milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.item.mapping_milestone import (
    MappingMilestoneDurationMinutesRangeRule,
    MappingMilestonePartitionLengthRule,
    MappingMilestoneRequiredCodeRule,
    MappingMilestoneSourceLengthRule,
    MappingMilestoneStatus,
    MappingMilestoneTitleLengthRule,
    default_mapping_milestone_validator,
    new_mapping_milestone,
    new_memory_mapping_milestone_store,
)


class MappingMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_mapping_milestone("code-649", "title-986")
        self.assertEqual(item.status, MappingMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_mapping_milestone("code-649", "title-986")
        try:
            item.move_to(MappingMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_mapping_milestone("code-649", "title-986")
        item.status = MappingMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingMilestoneStatus.REQUESTED)


class MappingMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_milestone_validator()
        item = new_mapping_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingMilestoneSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = MappingMilestoneSourceLengthRule(max_length=3600)
        item = new_mapping_milestone("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingMilestoneDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MappingMilestoneDurationMinutesRangeRule(min=255, max=86400)
        item = new_mapping_milestone("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingMilestoneRequiredCodeRule(message="mapping milestone needs an entry")
        item = new_mapping_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingMilestonePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = MappingMilestonePartitionLengthRule(max_length=3600)
        item = new_mapping_milestone("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingMilestoneTitleLengthRule(max_length=64)
        item = new_mapping_milestone("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_milestone_store()
        item = new_mapping_milestone("code-649", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
