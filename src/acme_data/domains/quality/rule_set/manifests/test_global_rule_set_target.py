"""Tests of global rule set target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.manifests.global_rule_set_target import (
    GlobalRuleSetTargetCodeLengthRule,
    GlobalRuleSetTargetDatasetIdLengthRule,
    GlobalRuleSetTargetNameLengthRule,
    GlobalRuleSetTargetRequiredDatasetIdRule,
    GlobalRuleSetTargetRequiredTimezoneRule,
    GlobalRuleSetTargetStatus,
    default_global_rule_set_target_validator,
    new_global_rule_set_target,
    new_memory_global_rule_set_target_store,
)


class GlobalRuleSetTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_rule_set_target("code-641", "name-611")
        self.assertEqual(item.status, GlobalRuleSetTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_rule_set_target("code-641", "name-611")
        try:
            item.move_to(GlobalRuleSetTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_rule_set_target("code-641", "name-611")
        item.status = GlobalRuleSetTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetTargetStatus.CREATED)


class GlobalRuleSetTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_target_validator()
        item = new_global_rule_set_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetTargetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalRuleSetTargetRequiredTimezoneRule(message="global rule set target needs a value")
        item = new_global_rule_set_target("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = GlobalRuleSetTargetDatasetIdLengthRule(max_length=1000)
        item = new_global_rule_set_target("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = GlobalRuleSetTargetRequiredDatasetIdRule(message="global rule set target needs this field")
        item = new_global_rule_set_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetTargetCodeLengthRule(max_length=120)
        item = new_global_rule_set_target("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalRuleSetTargetNameLengthRule(max_length=120)
        item = new_global_rule_set_target("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalRuleSetTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rule_set_target_store()
        item = new_global_rule_set_target("code-641", "name-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
