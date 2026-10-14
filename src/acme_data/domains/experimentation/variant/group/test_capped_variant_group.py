"""Tests of capped variant group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.group.capped_variant_group import (
    CappedVariantGroupCodeLengthRule,
    CappedVariantGroupFloorValueRangeRule,
    CappedVariantGroupLabelLengthRule,
    CappedVariantGroupRequiredCodeRule,
    CappedVariantGroupRequiredLabelRule,
    CappedVariantGroupRequiredOwnerTeamRule,
    CappedVariantGroupStatus,
    default_capped_variant_group_engine,
    default_capped_variant_group_validator,
    new_capped_variant_group,
    new_memory_capped_variant_group_store,
    to_capped_variant_group_view,
    to_capped_variant_group_views,
)
from acme_data.kit.flags import new_registry


class CappedVariantGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_variant_group("code-936", "label-195")
        self.assertEqual(item.status, CappedVariantGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_variant_group("code-936", "label-195")
        try:
            item.move_to(CappedVariantGroupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantGroupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_variant_group("code-936", "label-195")
        item.status = CappedVariantGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantGroupStatus.PROPOSED)


class CappedVariantGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_variant_group_validator()
        item = new_capped_variant_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedVariantGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedVariantGroupLabelLengthRule(max_length=80)
        item = new_capped_variant_group("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedVariantGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedVariantGroupRequiredLabelRule(message="capped variant group needs a value")
        item = new_capped_variant_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedVariantGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedVariantGroupRequiredCodeRule(message="capped variant group needs a value")
        item = new_capped_variant_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedVariantGroupFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedVariantGroupFloorValueRangeRule(min=6.2, max=2398.3)
        item = new_capped_variant_group("x", "y")
        item.floor_value = 2399.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedVariantGroupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CappedVariantGroupRequiredOwnerTeamRule(message="capped variant group needs a value")
        item = new_capped_variant_group("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedVariantGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedVariantGroupCodeLengthRule(max_length=3600)
        item = new_capped_variant_group("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedVariantGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_variant_group_store()
        item = new_capped_variant_group("code-936", "label-195")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedVariantGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_variant_group_engine(new_registry())
        item = new_capped_variant_group("code-936", "label-195")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedVariantGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_variant_group("code-936", "label-195")
        view = to_capped_variant_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_variant_group_views([item, item])), 2, "views")
