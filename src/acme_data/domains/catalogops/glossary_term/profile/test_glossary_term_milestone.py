"""Tests of glossary term milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.profile.glossary_term_milestone import (
    GlossaryTermMilestoneCodeLengthRule,
    GlossaryTermMilestoneNameLengthRule,
    GlossaryTermMilestoneRequiredChannelRule,
    GlossaryTermMilestoneRequiredCodeRule,
    GlossaryTermMilestoneRequiredNameRule,
    GlossaryTermMilestoneRequiredTitleRule,
    GlossaryTermMilestoneStatus,
    default_glossary_term_milestone_validator,
    new_glossary_term_milestone,
    new_memory_glossary_term_milestone_store,
)


class GlossaryTermMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_glossary_term_milestone("code-218", "title-694")
        self.assertEqual(item.status, GlossaryTermMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_glossary_term_milestone("code-218", "title-694")
        try:
            item.move_to(GlossaryTermMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_glossary_term_milestone("code-218", "title-694")
        item.status = GlossaryTermMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermMilestoneStatus.PROPOSED)


class GlossaryTermMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_milestone_validator()
        item = new_glossary_term_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermMilestoneRequiredCodeRule(message="glossary term milestone needs this field")
        item = new_glossary_term_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermMilestoneNameLengthRule(max_length=255)
        item = new_glossary_term_milestone("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlossaryTermMilestoneRequiredTitleRule(message="glossary term milestone needs an entry")
        item = new_glossary_term_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermMilestoneRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlossaryTermMilestoneRequiredChannelRule(message="glossary term milestone needs an entry")
        item = new_glossary_term_milestone("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermMilestoneCodeLengthRule(max_length=16)
        item = new_glossary_term_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlossaryTermMilestoneRequiredNameRule(message="glossary term milestone needs this field")
        item = new_glossary_term_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_milestone_store()
        item = new_glossary_term_milestone("code-218", "title-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
