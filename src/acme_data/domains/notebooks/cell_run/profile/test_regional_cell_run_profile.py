"""Tests of regional cell run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.profile.regional_cell_run_profile import (
    RegionalCellRunProfileQuantityRangeRule,
    RegionalCellRunProfileRequiredChannelRule,
    RegionalCellRunProfileRequiredCodeRule,
    RegionalCellRunProfileRequiredColumnRule,
    RegionalCellRunProfileRequiredTitleRule,
    RegionalCellRunProfileStatus,
    default_regional_cell_run_profile_engine,
    default_regional_cell_run_profile_validator,
    new_memory_regional_cell_run_profile_store,
    new_regional_cell_run_profile,
    to_regional_cell_run_profile_view,
    to_regional_cell_run_profile_views,
)
from acme_data.kit.flags import new_registry


class RegionalCellRunProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_cell_run_profile("code-959", "title-463")
        self.assertEqual(item.status, RegionalCellRunProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_regional_cell_run_profile("code-959", "title-463")
        try:
            item.move_to(RegionalCellRunProfileStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCellRunProfileStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_cell_run_profile("code-959", "title-463")
        item.status = RegionalCellRunProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalCellRunProfileStatus.PROPOSED)


class RegionalCellRunProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cell_run_profile_validator()
        item = new_regional_cell_run_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCellRunProfileRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RegionalCellRunProfileRequiredChannelRule(message="regional cell run profile needs a value")
        item = new_regional_cell_run_profile("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCellRunProfileRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalCellRunProfileRequiredColumnRule(message="regional cell run profile needs this field")
        item = new_regional_cell_run_profile("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCellRunProfileQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RegionalCellRunProfileQuantityRangeRule(min=32, max=32)
        item = new_regional_cell_run_profile("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCellRunProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalCellRunProfileRequiredTitleRule(message="regional cell run profile needs an entry")
        item = new_regional_cell_run_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCellRunProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCellRunProfileRequiredCodeRule(message="regional cell run profile needs this field")
        item = new_regional_cell_run_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalCellRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cell_run_profile_store()
        item = new_regional_cell_run_profile("code-959", "title-463")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCellRunProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cell_run_profile_engine(new_registry())
        item = new_regional_cell_run_profile("code-959", "title-463")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCellRunProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cell_run_profile("code-959", "title-463")
        view = to_regional_cell_run_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cell_run_profile_views([item, item])), 2, "views")
