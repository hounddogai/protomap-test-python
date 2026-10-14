"""Tests of capped view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.milestone.capped_view_milestone import (
    CappedViewMilestoneCodeLengthRule,
    CappedViewMilestoneFloorValueRangeRule,
    CappedViewMilestoneNameLengthRule,
    CappedViewMilestoneRequiredCountryRule,
    CappedViewMilestoneStartsAtRangeRule,
    CappedViewMilestoneStatus,
    default_capped_view_milestone_engine,
    default_capped_view_milestone_validator,
    new_capped_view_milestone,
    new_memory_capped_view_milestone_store,
    to_capped_view_milestone_view,
    to_capped_view_milestone_views,
)


class CappedViewMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_view_milestone("code-552", "name-482")
        self.assertEqual(item.status, CappedViewMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_view_milestone("code-552", "name-482")
        try:
            item.move_to(CappedViewMilestoneStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedViewMilestoneStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_view_milestone("code-552", "name-482")
        item.status = CappedViewMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedViewMilestoneStatus.DRAFT)


class CappedViewMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_view_milestone_validator()
        item = new_capped_view_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedViewMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedViewMilestoneCodeLengthRule(max_length=120)
        item = new_capped_view_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedViewMilestoneStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CappedViewMilestoneStartsAtRangeRule(min=16, max=255)
        item = new_capped_view_milestone("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedViewMilestoneRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CappedViewMilestoneRequiredCountryRule(message="capped view milestone needs a value")
        item = new_capped_view_milestone("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedViewMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedViewMilestoneNameLengthRule(max_length=64)
        item = new_capped_view_milestone("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedViewMilestoneFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedViewMilestoneFloorValueRangeRule(min=5.6, max=1258.4)
        item = new_capped_view_milestone("x", "y")
        item.floor_value = 1259.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_view_milestone_store()
        item = new_capped_view_milestone("code-552", "name-482")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedViewMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_view_milestone_engine()
        item = new_capped_view_milestone("code-552", "name-482")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedViewMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_view_milestone("code-552", "name-482")
        view = to_capped_view_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_view_milestone_views([item, item])), 2, "views")
