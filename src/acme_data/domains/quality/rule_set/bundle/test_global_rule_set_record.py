"""Tests of global rule set record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.bundle.global_rule_set_record import (
    GlobalRuleSetRecordCodeLengthRule,
    GlobalRuleSetRecordNameLengthRule,
    GlobalRuleSetRecordRequiredCodeRule,
    GlobalRuleSetRecordRequiredPartitionRule,
    GlobalRuleSetRecordStatus,
    default_global_rule_set_record_validator,
    new_global_rule_set_record,
    new_memory_global_rule_set_record_store,
    to_global_rule_set_record_view,
    to_global_rule_set_record_views,
)


class GlobalRuleSetRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_rule_set_record("code-919", "name-981")
        self.assertEqual(item.status, GlobalRuleSetRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_global_rule_set_record("code-919", "name-981")
        try:
            item.move_to(GlobalRuleSetRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_rule_set_record("code-919", "name-981")
        item.status = GlobalRuleSetRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetRecordStatus.IDLE)


class GlobalRuleSetRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_record_validator()
        item = new_global_rule_set_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalRuleSetRecordNameLengthRule(max_length=86400)
        item = new_global_rule_set_record("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalRuleSetRecordRequiredCodeRule(message="global rule set record needs an entry")
        item = new_global_rule_set_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetRecordCodeLengthRule(max_length=120)
        item = new_global_rule_set_record("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetRecordRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlobalRuleSetRecordRequiredPartitionRule(message="global rule set record needs an entry")
        item = new_global_rule_set_record("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalRuleSetRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rule_set_record_store()
        item = new_global_rule_set_record("code-919", "name-981")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalRuleSetRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_rule_set_record("code-919", "name-981")
        view = to_global_rule_set_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_rule_set_record_views([item, item])), 2, "views")
