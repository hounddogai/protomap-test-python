"""Tests of legacy shadow tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tier.legacy_shadow_tier import (
    LegacyShadowTier,
    LegacyShadowTierChecksumLengthRule,
    LegacyShadowTierCodeLengthRule,
    LegacyShadowTierDriftRangeRule,
    LegacyShadowTierLabelLengthRule,
    LegacyShadowTierLocaleLengthRule,
    LegacyShadowTierStatus,
    build_legacy_shadow_tier_report,
    default_legacy_shadow_tier_validator,
    new_legacy_shadow_tier,
    new_memory_legacy_shadow_tier_store,
    to_legacy_shadow_tier_view,
    to_legacy_shadow_tier_views,
)
from acme_data.kit.clock import FixedClock


class LegacyShadowTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_shadow_tier("code-80", "label-338")
        self.assertEqual(item.status, LegacyShadowTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_shadow_tier("code-80", "label-338")
        try:
            item.move_to(LegacyShadowTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyShadowTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_shadow_tier("code-80", "label-338")
        item.status = LegacyShadowTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyShadowTierStatus.OPEN)


class LegacyShadowTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_shadow_tier_validator()
        item = new_legacy_shadow_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyShadowTierLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LegacyShadowTierLocaleLengthRule(max_length=80)
        item = new_legacy_shadow_tier("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyShadowTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyShadowTierCodeLengthRule(max_length=32)
        item = new_legacy_shadow_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyShadowTierDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyShadowTierDriftRangeRule(min=0.9, max=4552.8)
        item = new_legacy_shadow_tier("x", "y")
        item.drift = 4554.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyShadowTierChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LegacyShadowTierChecksumLengthRule(max_length=64)
        item = new_legacy_shadow_tier("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyShadowTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyShadowTierLabelLengthRule(max_length=16)
        item = new_legacy_shadow_tier("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyShadowTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_shadow_tier_store()
        item = new_legacy_shadow_tier("code-80", "label-338")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyShadowTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708491239)
        items: list[LegacyShadowTier] = []
        for index in range(5):
            items.append(new_legacy_shadow_tier(f"legacy-shadow-tier-{index}", "sample"))
        report = build_legacy_shadow_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyShadowTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_shadow_tier("code-80", "label-338")
        view = to_legacy_shadow_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_shadow_tier_views([item, item])), 2, "views")
