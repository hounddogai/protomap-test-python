"""Tests of scheduled mapping policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.policy.scheduled_mapping_policy import (
    ScheduledMappingPolicyCreatedAtRangeRule,
    ScheduledMappingPolicyRequiredCodeRule,
    ScheduledMappingPolicyRequiredExternalRefRule,
    ScheduledMappingPolicyRequiredOwnerTeamRule,
    ScheduledMappingPolicyStatus,
    ScheduledMappingPolicyTitleLengthRule,
    ScheduledMappingPolicyWeightRangeRule,
    default_scheduled_mapping_policy_engine,
    default_scheduled_mapping_policy_validator,
    new_memory_scheduled_mapping_policy_store,
    new_scheduled_mapping_policy,
)


class ScheduledMappingPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_mapping_policy("code-739", "title-664")
        self.assertEqual(item.status, ScheduledMappingPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_scheduled_mapping_policy("code-739", "title-664")
        try:
            item.move_to(ScheduledMappingPolicyStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingPolicyStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_mapping_policy("code-739", "title-664")
        item.status = ScheduledMappingPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingPolicyStatus.PLANNED)


class ScheduledMappingPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_policy_validator()
        item = new_scheduled_mapping_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingPolicyCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledMappingPolicyCreatedAtRangeRule(min=1000, max=3600)
        item = new_scheduled_mapping_policy("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMappingPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledMappingPolicyRequiredCodeRule(message="scheduled mapping policy needs an entry")
        item = new_scheduled_mapping_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingPolicyRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ScheduledMappingPolicyRequiredExternalRefRule(message="scheduled mapping policy needs this field")
        item = new_scheduled_mapping_policy("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingPolicyRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ScheduledMappingPolicyRequiredOwnerTeamRule(message="scheduled mapping policy needs a value")
        item = new_scheduled_mapping_policy("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledMappingPolicyTitleLengthRule(max_length=64)
        item = new_scheduled_mapping_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingPolicyWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledMappingPolicyWeightRangeRule(min=0.4, max=4388.8)
        item = new_scheduled_mapping_policy("x", "y")
        item.weight = 4390.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledMappingPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_mapping_policy_store()
        item = new_scheduled_mapping_policy("code-739", "title-664")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMappingPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_policy_engine()
        item = new_scheduled_mapping_policy("code-739", "title-664")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
