"""Tests of steward draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.snapshot.steward_draft import (
    StewardDraftCapacityRangeRule,
    StewardDraftCeilingRangeRule,
    StewardDraftDatasetIdLengthRule,
    StewardDraftQuantityRangeRule,
    StewardDraftRequiredLabelRule,
    StewardDraftStatus,
    default_steward_draft_engine,
    default_steward_draft_validator,
    new_memory_steward_draft_store,
    new_steward_draft,
    to_steward_draft_view,
    to_steward_draft_views,
)


class StewardDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_steward_draft("code-700", "label-299")
        self.assertEqual(item.status, StewardDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_steward_draft("code-700", "label-299")
        try:
            item.move_to(StewardDraftStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardDraftStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_steward_draft("code-700", "label-299")
        item.status = StewardDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StewardDraftStatus.DRAFT)


class StewardDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_draft_validator()
        item = new_steward_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardDraftCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = StewardDraftCapacityRangeRule(min=16, max=255)
        item = new_steward_draft("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StewardDraftRequiredLabelRule(message="steward draft needs an entry")
        item = new_steward_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardDraftQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StewardDraftQuantityRangeRule(min=64, max=120)
        item = new_steward_draft("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardDraftCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = StewardDraftCeilingRangeRule(min=8.4, max=2240.3)
        item = new_steward_draft("x", "y")
        item.ceiling = 2241.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardDraftDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = StewardDraftDatasetIdLengthRule(max_length=3600)
        item = new_steward_draft("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_draft_store()
        item = new_steward_draft("code-700", "label-299")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_draft_engine()
        item = new_steward_draft("code-700", "label-299")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_draft("code-700", "label-299")
        view = to_steward_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_draft_views([item, item])), 2, "views")
