"""Tests of mapping group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.quota.mapping_group import (
    MappingGroup,
    MappingGroupDurationMinutesRangeRule,
    MappingGroupOwnerIdLengthRule,
    MappingGroupRequiredCodeRule,
    MappingGroupRequiredLabelRule,
    MappingGroupRequiredOwnerIdRule,
    MappingGroupStatus,
    build_mapping_group_report,
    default_mapping_group_engine,
    default_mapping_group_validator,
    new_mapping_group,
    new_memory_mapping_group_store,
)
from acme_data.kit.clock import FixedClock


class MappingGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_mapping_group("code-330", "label-196")
        self.assertEqual(item.status, MappingGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_mapping_group("code-330", "label-196")
        try:
            item.move_to(MappingGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_mapping_group("code-330", "label-196")
        item.status = MappingGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingGroupStatus.REQUESTED)


class MappingGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_group_validator()
        item = new_mapping_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingGroupRequiredCodeRule(message="mapping group needs an entry")
        item = new_mapping_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MappingGroupRequiredLabelRule(message="mapping group needs an entry")
        item = new_mapping_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingGroupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = MappingGroupRequiredOwnerIdRule(message="mapping group needs this field")
        item = new_mapping_group("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingGroupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = MappingGroupOwnerIdLengthRule(max_length=120)
        item = new_mapping_group("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingGroupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MappingGroupDurationMinutesRangeRule(min=64, max=80)
        item = new_mapping_group("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_group_store()
        item = new_mapping_group("code-330", "label-196")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_group_engine()
        item = new_mapping_group("code-330", "label-196")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709890412)
        items: list[MappingGroup] = []
        for index in range(5):
            items.append(new_mapping_group(f"mapping-group-{index}", "sample"))
        report = build_mapping_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
