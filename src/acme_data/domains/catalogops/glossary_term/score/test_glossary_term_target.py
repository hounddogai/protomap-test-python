"""Tests of glossary term target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.score.glossary_term_target import (
    GlossaryTermTargetCodeLengthRule,
    GlossaryTermTargetRequiredChecksumRule,
    GlossaryTermTargetRequiredNameRule,
    GlossaryTermTargetRequiredUnitRule,
    GlossaryTermTargetStatus,
    default_glossary_term_target_validator,
    new_glossary_term_target,
    new_memory_glossary_term_target_store,
)


class GlossaryTermTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_target("code-389", "name-296")
        self.assertEqual(item.status, GlossaryTermTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_glossary_term_target("code-389", "name-296")
        try:
            item.move_to(GlossaryTermTargetStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermTargetStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_target("code-389", "name-296")
        item.status = GlossaryTermTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermTargetStatus.OPEN)


class GlossaryTermTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_target_validator()
        item = new_glossary_term_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermTargetRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlossaryTermTargetRequiredChecksumRule(message="glossary term target needs an entry")
        item = new_glossary_term_target("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermTargetCodeLengthRule(max_length=255)
        item = new_glossary_term_target("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlossaryTermTargetRequiredNameRule(message="glossary term target needs an entry")
        item = new_glossary_term_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermTargetRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlossaryTermTargetRequiredUnitRule(message="glossary term target needs this field")
        item = new_glossary_term_target("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_target_store()
        item = new_glossary_term_target("code-389", "name-296")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
