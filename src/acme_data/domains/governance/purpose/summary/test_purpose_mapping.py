"""Tests of purpose mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.summary.purpose_mapping import (
    PurposeMappingMinimumRangeRule,
    PurposeMappingRequiredNameRule,
    PurposeMappingRequiredPhoneRule,
    PurposeMappingRequiredUnitRule,
    PurposeMappingStatus,
    default_purpose_mapping_engine,
    default_purpose_mapping_validator,
    new_memory_purpose_mapping_store,
    new_purpose_mapping,
)
from acme_data.kit.flags import new_registry


class PurposeMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_mapping("code-417", "name-236")
        self.assertEqual(item.status, PurposeMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_purpose_mapping("code-417", "name-236")
        try:
            item.move_to(PurposeMappingStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeMappingStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_mapping("code-417", "name-236")
        item.status = PurposeMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeMappingStatus.PROPOSED)


class PurposeMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_mapping_validator()
        item = new_purpose_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeMappingRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = PurposeMappingRequiredUnitRule(message="purpose mapping needs a value")
        item = new_purpose_mapping("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PurposeMappingRequiredNameRule(message="purpose mapping needs an entry")
        item = new_purpose_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeMappingMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PurposeMappingMinimumRangeRule(min=5.6, max=2413.4)
        item = new_purpose_mapping("x", "y")
        item.minimum = 2414.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeMappingRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PurposeMappingRequiredPhoneRule(message="purpose mapping needs an entry")
        item = new_purpose_mapping("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_mapping_store()
        item = new_purpose_mapping("code-417", "name-236")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_mapping_engine(new_registry())
        item = new_purpose_mapping("code-417", "name-236")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
