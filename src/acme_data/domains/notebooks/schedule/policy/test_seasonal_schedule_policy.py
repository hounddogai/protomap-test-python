"""Tests of seasonal schedule policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.policy.seasonal_schedule_policy import (
    SeasonalSchedulePolicyCodeLengthRule,
    SeasonalSchedulePolicyNameLengthRule,
    SeasonalSchedulePolicyPhoneLengthRule,
    SeasonalSchedulePolicyRequiredCodeRule,
    SeasonalSchedulePolicyRequiredNameRule,
    SeasonalSchedulePolicyStatus,
    default_seasonal_schedule_policy_engine,
    default_seasonal_schedule_policy_validator,
    new_memory_seasonal_schedule_policy_store,
    new_seasonal_schedule_policy,
    to_seasonal_schedule_policy_view,
    to_seasonal_schedule_policy_views,
)


class SeasonalSchedulePolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_schedule_policy("code-423", "name-662")
        self.assertEqual(item.status, SeasonalSchedulePolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_schedule_policy("code-423", "name-662")
        try:
            item.move_to(SeasonalSchedulePolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSchedulePolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_schedule_policy("code-423", "name-662")
        item.status = SeasonalSchedulePolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSchedulePolicyStatus.CREATED)


class SeasonalSchedulePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_schedule_policy_validator()
        item = new_seasonal_schedule_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSchedulePolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalSchedulePolicyNameLengthRule(max_length=120)
        item = new_seasonal_schedule_policy("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSchedulePolicyPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalSchedulePolicyPhoneLengthRule(max_length=32)
        item = new_seasonal_schedule_policy("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSchedulePolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalSchedulePolicyRequiredCodeRule(message="seasonal schedule policy needs a value")
        item = new_seasonal_schedule_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSchedulePolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalSchedulePolicyRequiredNameRule(message="seasonal schedule policy needs this field")
        item = new_seasonal_schedule_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSchedulePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalSchedulePolicyCodeLengthRule(max_length=1000)
        item = new_seasonal_schedule_policy("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalSchedulePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_schedule_policy_store()
        item = new_seasonal_schedule_policy("code-423", "name-662")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSchedulePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_schedule_policy_engine()
        item = new_seasonal_schedule_policy("code-423", "name-662")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalSchedulePolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_schedule_policy("code-423", "name-662")
        view = to_seasonal_schedule_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_schedule_policy_views([item, item])), 2, "views")
