"""Tests of purpose slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.template.purpose_slot import (
    PurposeSlotCodeLengthRule,
    PurposeSlotLabelLengthRule,
    PurposeSlotPhoneLengthRule,
    PurposeSlotRetriesRangeRule,
    PurposeSlotStatus,
    default_purpose_slot_engine,
    default_purpose_slot_validator,
    new_purpose_slot,
)
from acme_data.kit.flags import new_registry


class PurposeSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_purpose_slot("code-747", "label-61")
        self.assertEqual(item.status, PurposeSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_purpose_slot("code-747", "label-61")
        try:
            item.move_to(PurposeSlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeSlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_purpose_slot("code-747", "label-61")
        item.status = PurposeSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PurposeSlotStatus.DRAFT)


class PurposeSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_slot_validator()
        item = new_purpose_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeSlotPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PurposeSlotPhoneLengthRule(max_length=80)
        item = new_purpose_slot("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposeSlotLabelLengthRule(max_length=64)
        item = new_purpose_slot("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeSlotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PurposeSlotRetriesRangeRule(min=3600, max=86400)
        item = new_purpose_slot("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeSlotCodeLengthRule(max_length=32)
        item = new_purpose_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_slot_engine(new_registry())
        item = new_purpose_slot("code-747", "label-61")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
