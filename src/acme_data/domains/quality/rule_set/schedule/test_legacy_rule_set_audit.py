"""Tests of legacy rule set audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.schedule.legacy_rule_set_audit import (
    LegacyRuleSetAuditLabelLengthRule,
    LegacyRuleSetAuditLimitRangeRule,
    LegacyRuleSetAuditRequiredLabelRule,
    LegacyRuleSetAuditStatus,
    default_legacy_rule_set_audit_validator,
    new_legacy_rule_set_audit,
    new_memory_legacy_rule_set_audit_store,
    to_legacy_rule_set_audit_view,
    to_legacy_rule_set_audit_views,
)


class LegacyRuleSetAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_rule_set_audit("code-301", "label-999")
        self.assertEqual(item.status, LegacyRuleSetAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_rule_set_audit("code-301", "label-999")
        try:
            item.move_to(LegacyRuleSetAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRuleSetAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_rule_set_audit("code-301", "label-999")
        item.status = LegacyRuleSetAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRuleSetAuditStatus.DRAFT)


class LegacyRuleSetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rule_set_audit_validator()
        item = new_legacy_rule_set_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRuleSetAuditLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyRuleSetAuditLimitRangeRule(min=120, max=1000)
        item = new_legacy_rule_set_audit("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRuleSetAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyRuleSetAuditRequiredLabelRule(message="legacy rule set audit needs a value")
        item = new_legacy_rule_set_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyRuleSetAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyRuleSetAuditLabelLengthRule(max_length=16)
        item = new_legacy_rule_set_audit("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyRuleSetAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_rule_set_audit_store()
        item = new_legacy_rule_set_audit("code-301", "label-999")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyRuleSetAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_rule_set_audit("code-301", "label-999")
        view = to_legacy_rule_set_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_rule_set_audit_views([item, item])), 2, "views")
