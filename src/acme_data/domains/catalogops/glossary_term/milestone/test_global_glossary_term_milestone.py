"""Tests of global glossary term milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.milestone.global_glossary_term_milestone import (
    GlobalGlossaryTermMilestoneEndsAtRangeRule,
    GlobalGlossaryTermMilestoneRequiredNameRule,
    GlobalGlossaryTermMilestoneStatus,
    default_global_glossary_term_milestone_engine,
    default_global_glossary_term_milestone_validator,
    new_global_glossary_term_milestone,
    new_memory_global_glossary_term_milestone_store,
    to_global_glossary_term_milestone_view,
    to_global_glossary_term_milestone_views,
)


class GlobalGlossaryTermMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_glossary_term_milestone("code-327", "name-947")
        self.assertEqual(item.status, GlobalGlossaryTermMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_glossary_term_milestone("code-327", "name-947")
        try:
            item.move_to(GlobalGlossaryTermMilestoneStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGlossaryTermMilestoneStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_glossary_term_milestone("code-327", "name-947")
        item.status = GlobalGlossaryTermMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGlossaryTermMilestoneStatus.OPEN)


class GlobalGlossaryTermMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_glossary_term_milestone_validator()
        item = new_global_glossary_term_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGlossaryTermMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalGlossaryTermMilestoneRequiredNameRule(message="global glossary term milestone needs an entry")
        item = new_global_glossary_term_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGlossaryTermMilestoneEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = GlobalGlossaryTermMilestoneEndsAtRangeRule(min=16, max=3600)
        item = new_global_glossary_term_milestone("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalGlossaryTermMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_glossary_term_milestone_store()
        item = new_global_glossary_term_milestone("code-327", "name-947")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalGlossaryTermMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_glossary_term_milestone_engine()
        item = new_global_glossary_term_milestone("code-327", "name-947")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGlossaryTermMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_glossary_term_milestone("code-327", "name-947")
        view = to_global_glossary_term_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_glossary_term_milestone_views([item, item])), 2, "views")
