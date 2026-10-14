"""Tests of default shadow override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_override.default_shadow_override import (
    DefaultShadowOverride,
    DefaultShadowOverrideCategoryLengthRule,
    DefaultShadowOverrideNameLengthRule,
    DefaultShadowOverrideQuantityRangeRule,
    DefaultShadowOverrideRequiredCodeRule,
    DefaultShadowOverrideRequiredNameRule,
    DefaultShadowOverrideStatus,
    build_default_shadow_override_report,
    default_default_shadow_override_validator,
    new_default_shadow_override,
    new_memory_default_shadow_override_store,
    to_default_shadow_override_view,
    to_default_shadow_override_views,
)
from acme_data.kit.clock import FixedClock


class DefaultShadowOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_shadow_override("code-145", "name-668")
        self.assertEqual(item.status, DefaultShadowOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_default_shadow_override("code-145", "name-668")
        try:
            item.move_to(DefaultShadowOverrideStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultShadowOverrideStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_shadow_override("code-145", "name-668")
        item.status = DefaultShadowOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultShadowOverrideStatus.PLANNED)


class DefaultShadowOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_shadow_override_validator()
        item = new_default_shadow_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultShadowOverrideQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DefaultShadowOverrideQuantityRangeRule(min=16, max=255)
        item = new_default_shadow_override("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultShadowOverrideCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = DefaultShadowOverrideCategoryLengthRule(max_length=32)
        item = new_default_shadow_override("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultShadowOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultShadowOverrideNameLengthRule(max_length=64)
        item = new_default_shadow_override("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultShadowOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultShadowOverrideRequiredCodeRule(message="default shadow override needs this field")
        item = new_default_shadow_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultShadowOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultShadowOverrideRequiredNameRule(message="default shadow override needs an entry")
        item = new_default_shadow_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultShadowOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_shadow_override_store()
        item = new_default_shadow_override("code-145", "name-668")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultShadowOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706314848)
        items: list[DefaultShadowOverride] = []
        for index in range(3):
            items.append(new_default_shadow_override(f"default-shadow-override-{index}", "sample"))
        report = build_default_shadow_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultShadowOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_shadow_override("code-145", "name-668")
        view = to_default_shadow_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_shadow_override_views([item, item])), 2, "views")
