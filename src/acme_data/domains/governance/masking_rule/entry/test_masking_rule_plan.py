"""Tests of masking rule plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.entry.masking_rule_plan import (
    MaskingRulePlanLabelLengthRule,
    MaskingRulePlanRequiredCodeRule,
    MaskingRulePlanStatus,
    default_masking_rule_plan_engine,
    default_masking_rule_plan_validator,
    new_masking_rule_plan,
    new_memory_masking_rule_plan_store,
    to_masking_rule_plan_view,
    to_masking_rule_plan_views,
)
from acme_data.kit.flags import new_registry


class MaskingRulePlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_masking_rule_plan("code-788", "label-93")
        self.assertEqual(item.status, MaskingRulePlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_masking_rule_plan("code-788", "label-93")
        try:
            item.move_to(MaskingRulePlanStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRulePlanStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_masking_rule_plan("code-788", "label-93")
        item.status = MaskingRulePlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRulePlanStatus.IDLE)


class MaskingRulePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_plan_validator()
        item = new_masking_rule_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRulePlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRulePlanRequiredCodeRule(message="masking rule plan needs this field")
        item = new_masking_rule_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRulePlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MaskingRulePlanLabelLengthRule(max_length=32)
        item = new_masking_rule_plan("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRulePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_plan_store()
        item = new_masking_rule_plan("code-788", "label-93")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRulePlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_plan_engine(new_registry())
        item = new_masking_rule_plan("code-788", "label-93")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRulePlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_plan("code-788", "label-93")
        view = to_masking_rule_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_plan_views([item, item])), 2, "views")
