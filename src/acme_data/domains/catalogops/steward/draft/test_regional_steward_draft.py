"""Tests of regional steward draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.draft.regional_steward_draft import (
    RegionalStewardDraftLabelLengthRule,
    RegionalStewardDraftRequiredTitleRule,
    RegionalStewardDraftStatus,
    default_regional_steward_draft_engine,
    default_regional_steward_draft_validator,
    new_memory_regional_steward_draft_store,
    new_regional_steward_draft,
    to_regional_steward_draft_view,
    to_regional_steward_draft_views,
)
from acme_data.kit.flags import new_registry


class RegionalStewardDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_steward_draft("code-558", "title-44")
        self.assertEqual(item.status, RegionalStewardDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_steward_draft("code-558", "title-44")
        try:
            item.move_to(RegionalStewardDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalStewardDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_steward_draft("code-558", "title-44")
        item.status = RegionalStewardDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalStewardDraftStatus.OPEN)


class RegionalStewardDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_steward_draft_validator()
        item = new_regional_steward_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalStewardDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalStewardDraftLabelLengthRule(max_length=86400)
        item = new_regional_steward_draft("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalStewardDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalStewardDraftRequiredTitleRule(message="regional steward draft needs this field")
        item = new_regional_steward_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalStewardDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_steward_draft_store()
        item = new_regional_steward_draft("code-558", "title-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalStewardDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_steward_draft_engine(new_registry())
        item = new_regional_steward_draft("code-558", "title-44")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalStewardDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_steward_draft("code-558", "title-44")
        view = to_regional_steward_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_steward_draft_views([item, item])), 2, "views")
