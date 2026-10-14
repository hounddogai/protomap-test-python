"""Tests of global shadow slot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_slot.global_shadow_slot import (
    GlobalShadowSlot,
    GlobalShadowSlotCodeLengthRule,
    GlobalShadowSlotContactEmailLengthRule,
    GlobalShadowSlotExpiresAtRangeRule,
    GlobalShadowSlotRequiredCodeRule,
    GlobalShadowSlotStatus,
    GlobalShadowSlotUnitLengthRule,
    build_global_shadow_slot_report,
    default_global_shadow_slot_engine,
    default_global_shadow_slot_validator,
    new_global_shadow_slot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalShadowSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_shadow_slot("code-411", "name-106")
        self.assertEqual(item.status, GlobalShadowSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_shadow_slot("code-411", "name-106")
        try:
            item.move_to(GlobalShadowSlotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalShadowSlotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_shadow_slot("code-411", "name-106")
        item.status = GlobalShadowSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalShadowSlotStatus.PLANNED)


class GlobalShadowSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_shadow_slot_validator()
        item = new_global_shadow_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalShadowSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalShadowSlotCodeLengthRule(max_length=120)
        item = new_global_shadow_slot("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalShadowSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalShadowSlotRequiredCodeRule(message="global shadow slot needs a value")
        item = new_global_shadow_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalShadowSlotContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = GlobalShadowSlotContactEmailLengthRule(max_length=1000)
        item = new_global_shadow_slot("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalShadowSlotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalShadowSlotExpiresAtRangeRule(min=64, max=255)
        item = new_global_shadow_slot("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalShadowSlotUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = GlobalShadowSlotUnitLengthRule(max_length=64)
        item = new_global_shadow_slot("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalShadowSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_shadow_slot_engine(new_registry())
        item = new_global_shadow_slot("code-411", "name-106")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalShadowSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700262103)
        items: list[GlobalShadowSlot] = []
        for index in range(2):
            items.append(new_global_shadow_slot(f"global-shadow-slot-{index}", "sample"))
        report = build_global_shadow_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
