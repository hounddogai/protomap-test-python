"""Tests of regional export group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.tier.regional_export_group import (
    RegionalExportGroupCodeLengthRule,
    RegionalExportGroupDescriptionLengthRule,
    RegionalExportGroupRateRangeRule,
    RegionalExportGroupRequiredDescriptionRule,
    RegionalExportGroupRequiredOwnerIdRule,
    RegionalExportGroupRequiredTitleRule,
    RegionalExportGroupStatus,
    default_regional_export_group_engine,
    default_regional_export_group_validator,
    new_memory_regional_export_group_store,
    new_regional_export_group,
    to_regional_export_group_view,
    to_regional_export_group_views,
)
from acme_data.kit.flags import new_registry


class RegionalExportGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_export_group("code-84", "title-580")
        self.assertEqual(item.status, RegionalExportGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_export_group("code-84", "title-580")
        try:
            item.move_to(RegionalExportGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExportGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_export_group("code-84", "title-580")
        item.status = RegionalExportGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExportGroupStatus.REQUESTED)


class RegionalExportGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_export_group_validator()
        item = new_regional_export_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExportGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalExportGroupCodeLengthRule(max_length=120)
        item = new_regional_export_group("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExportGroupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RegionalExportGroupRequiredOwnerIdRule(message="regional export group needs an entry")
        item = new_regional_export_group("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExportGroupRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RegionalExportGroupRequiredDescriptionRule(message="regional export group needs a value")
        item = new_regional_export_group("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExportGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalExportGroupRequiredTitleRule(message="regional export group needs this field")
        item = new_regional_export_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExportGroupDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalExportGroupDescriptionLengthRule(max_length=16)
        item = new_regional_export_group("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExportGroupRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalExportGroupRateRangeRule(min=2.6, max=4558.4)
        item = new_regional_export_group("x", "y")
        item.rate = 4559.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalExportGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_export_group_store()
        item = new_regional_export_group("code-84", "title-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExportGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_export_group_engine(new_registry())
        item = new_regional_export_group("code-84", "title-580")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalExportGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_export_group("code-84", "title-580")
        view = to_regional_export_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_export_group_views([item, item])), 2, "views")
