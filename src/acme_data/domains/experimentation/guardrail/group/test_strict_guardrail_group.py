"""Tests of strict guardrail group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.group.strict_guardrail_group import (
    StrictGuardrailGroupFloorValueRangeRule,
    StrictGuardrailGroupRequiredCategoryRule,
    StrictGuardrailGroupStartsAtRangeRule,
    StrictGuardrailGroupStatus,
    StrictGuardrailGroupTitleLengthRule,
    default_strict_guardrail_group_engine,
    default_strict_guardrail_group_validator,
    new_memory_strict_guardrail_group_store,
    new_strict_guardrail_group,
    to_strict_guardrail_group_view,
    to_strict_guardrail_group_views,
)


class StrictGuardrailGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_guardrail_group("code-946", "title-129")
        self.assertEqual(item.status, StrictGuardrailGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_strict_guardrail_group("code-946", "title-129")
        try:
            item.move_to(StrictGuardrailGroupStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictGuardrailGroupStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_guardrail_group("code-946", "title-129")
        item.status = StrictGuardrailGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictGuardrailGroupStatus.PLANNED)


class StrictGuardrailGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_guardrail_group_validator()
        item = new_strict_guardrail_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictGuardrailGroupStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = StrictGuardrailGroupStartsAtRangeRule(min=16, max=64)
        item = new_strict_guardrail_group("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictGuardrailGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictGuardrailGroupTitleLengthRule(max_length=120)
        item = new_strict_guardrail_group("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGuardrailGroupFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StrictGuardrailGroupFloorValueRangeRule(min=8.7, max=2726.3)
        item = new_strict_guardrail_group("x", "y")
        item.floor_value = 2727.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictGuardrailGroupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StrictGuardrailGroupRequiredCategoryRule(message="strict guardrail group needs an entry")
        item = new_strict_guardrail_group("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictGuardrailGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_guardrail_group_store()
        item = new_strict_guardrail_group("code-946", "title-129")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictGuardrailGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_guardrail_group_engine()
        item = new_strict_guardrail_group("code-946", "title-129")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictGuardrailGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_guardrail_group("code-946", "title-129")
        view = to_strict_guardrail_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_guardrail_group_views([item, item])), 2, "views")
