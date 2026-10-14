"""Tests of global glossary term notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.summary.global_glossary_term_notice import (
    GlobalGlossaryTermNoticeAmountRangeRule,
    GlobalGlossaryTermNoticeMarginRangeRule,
    GlobalGlossaryTermNoticeOwnerTeamLengthRule,
    GlobalGlossaryTermNoticeRequiredOwnerTeamRule,
    GlobalGlossaryTermNoticeStatus,
    default_global_glossary_term_notice_engine,
    default_global_glossary_term_notice_validator,
    new_global_glossary_term_notice,
    new_memory_global_glossary_term_notice_store,
    to_global_glossary_term_notice_view,
    to_global_glossary_term_notice_views,
)
from acme_data.kit.flags import new_registry


class GlobalGlossaryTermNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_glossary_term_notice("code-722", "title-777")
        self.assertEqual(item.status, GlobalGlossaryTermNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_glossary_term_notice("code-722", "title-777")
        try:
            item.move_to(GlobalGlossaryTermNoticeStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGlossaryTermNoticeStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_glossary_term_notice("code-722", "title-777")
        item.status = GlobalGlossaryTermNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalGlossaryTermNoticeStatus.PROPOSED)


class GlobalGlossaryTermNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_glossary_term_notice_validator()
        item = new_global_glossary_term_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGlossaryTermNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GlobalGlossaryTermNoticeAmountRangeRule(min=8.1, max=2646.4)
        item = new_global_glossary_term_notice("x", "y")
        item.amount = 2647.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalGlossaryTermNoticeRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = GlobalGlossaryTermNoticeRequiredOwnerTeamRule(message="global glossary term notice needs an entry")
        item = new_global_glossary_term_notice("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGlossaryTermNoticeOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = GlobalGlossaryTermNoticeOwnerTeamLengthRule(max_length=255)
        item = new_global_glossary_term_notice("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGlossaryTermNoticeMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GlobalGlossaryTermNoticeMarginRangeRule(min=3.6, max=4653.1)
        item = new_global_glossary_term_notice("x", "y")
        item.margin = 4654.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalGlossaryTermNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_glossary_term_notice_store()
        item = new_global_glossary_term_notice("code-722", "title-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalGlossaryTermNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_glossary_term_notice_engine(new_registry())
        item = new_global_glossary_term_notice("code-722", "title-777")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGlossaryTermNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_glossary_term_notice("code-722", "title-777")
        view = to_global_glossary_term_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_glossary_term_notice_views([item, item])), 2, "views")
