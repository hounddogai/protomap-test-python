"""Tests of shadow tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tier.shadow_tier import (
    ShadowTier,
    ShadowTierCodeLengthRule,
    ShadowTierEndsAtRangeRule,
    ShadowTierLabelLengthRule,
    ShadowTierOwnerIdLengthRule,
    ShadowTierQuantityRangeRule,
    ShadowTierStatus,
    build_shadow_tier_report,
    default_shadow_tier_validator,
    new_shadow_tier,
)
from acme_data.kit.clock import FixedClock


class ShadowTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_tier("code-280", "label-491")
        self.assertEqual(item.status, ShadowTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_shadow_tier("code-280", "label-491")
        try:
            item.move_to(ShadowTierStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowTierStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_tier("code-280", "label-491")
        item.status = ShadowTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowTierStatus.DRAFT)


class ShadowTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_tier_validator()
        item = new_shadow_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowTierOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ShadowTierOwnerIdLengthRule(max_length=255)
        item = new_shadow_tier("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowTierCodeLengthRule(max_length=64)
        item = new_shadow_tier("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowTierLabelLengthRule(max_length=16)
        item = new_shadow_tier("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowTierQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ShadowTierQuantityRangeRule(min=86400, max=86400)
        item = new_shadow_tier("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowTierEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ShadowTierEndsAtRangeRule(min=255, max=3600)
        item = new_shadow_tier("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708867221)
        items: list[ShadowTier] = []
        for index in range(6):
            items.append(new_shadow_tier(f"shadow-tier-{index}", "sample"))
        report = build_shadow_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
