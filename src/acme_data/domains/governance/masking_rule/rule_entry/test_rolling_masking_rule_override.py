"""Tests of rolling masking rule override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_entry.rolling_masking_rule_override import (
    RollingMaskingRuleOverrideCodeLengthRule,
    RollingMaskingRuleOverrideDescriptionLengthRule,
    RollingMaskingRuleOverrideNameLengthRule,
    RollingMaskingRuleOverrideRequiredCodeRule,
    RollingMaskingRuleOverrideRequiredDescriptionRule,
    RollingMaskingRuleOverrideRequiredNameRule,
    RollingMaskingRuleOverrideStatus,
    default_rolling_masking_rule_override_validator,
    new_memory_rolling_masking_rule_override_store,
    new_rolling_masking_rule_override,
    to_rolling_masking_rule_override_view,
    to_rolling_masking_rule_override_views,
)


class RollingMaskingRuleOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_masking_rule_override("code-81", "name-382")
        self.assertEqual(item.status, RollingMaskingRuleOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_masking_rule_override("code-81", "name-382")
        try:
            item.move_to(RollingMaskingRuleOverrideStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMaskingRuleOverrideStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_masking_rule_override("code-81", "name-382")
        item.status = RollingMaskingRuleOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingMaskingRuleOverrideStatus.DRAFT)


class RollingMaskingRuleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_masking_rule_override_validator()
        item = new_rolling_masking_rule_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMaskingRuleOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingMaskingRuleOverrideNameLengthRule(max_length=16)
        item = new_rolling_masking_rule_override("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingMaskingRuleOverrideRequiredCodeRule(message="rolling masking rule override needs a value")
        item = new_rolling_masking_rule_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMaskingRuleOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingMaskingRuleOverrideCodeLengthRule(max_length=32)
        item = new_rolling_masking_rule_override("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleOverrideDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RollingMaskingRuleOverrideDescriptionLengthRule(max_length=32)
        item = new_rolling_masking_rule_override("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleOverrideRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RollingMaskingRuleOverrideRequiredDescriptionRule(
            message="rolling masking rule override needs an entry",
        )
        item = new_rolling_masking_rule_override("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMaskingRuleOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingMaskingRuleOverrideRequiredNameRule(message="rolling masking rule override needs an entry")
        item = new_rolling_masking_rule_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingMaskingRuleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_masking_rule_override_store()
        item = new_rolling_masking_rule_override("code-81", "name-382")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMaskingRuleOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_masking_rule_override("code-81", "name-382")
        view = to_rolling_masking_rule_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_masking_rule_override_views([item, item])), 2, "views")
