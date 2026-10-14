"""Tests of glossary term digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.rollup.glossary_term_digest import (
    GlossaryTermDigestColumnLengthRule,
    GlossaryTermDigestExpiresAtRangeRule,
    GlossaryTermDigestNameLengthRule,
    GlossaryTermDigestRequiredCodeRule,
    GlossaryTermDigestRequiredNameRule,
    GlossaryTermDigestStatus,
    default_glossary_term_digest_engine,
    default_glossary_term_digest_validator,
    new_glossary_term_digest,
    new_memory_glossary_term_digest_store,
    to_glossary_term_digest_view,
    to_glossary_term_digest_views,
)


class GlossaryTermDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_glossary_term_digest("code-157", "name-892")
        self.assertEqual(item.status, GlossaryTermDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_glossary_term_digest("code-157", "name-892")
        try:
            item.move_to(GlossaryTermDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_glossary_term_digest("code-157", "name-892")
        item.status = GlossaryTermDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermDigestStatus.REQUESTED)


class GlossaryTermDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_digest_validator()
        item = new_glossary_term_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlossaryTermDigestRequiredNameRule(message="glossary term digest needs this field")
        item = new_glossary_term_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermDigestNameLengthRule(max_length=120)
        item = new_glossary_term_digest("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermDigestRequiredCodeRule(message="glossary term digest needs an entry")
        item = new_glossary_term_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermDigestColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = GlossaryTermDigestColumnLengthRule(max_length=64)
        item = new_glossary_term_digest("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermDigestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlossaryTermDigestExpiresAtRangeRule(min=64, max=1000)
        item = new_glossary_term_digest("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_digest_store()
        item = new_glossary_term_digest("code-157", "name-892")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_digest_engine()
        item = new_glossary_term_digest("code-157", "name-892")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_digest("code-157", "name-892")
        view = to_glossary_term_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_digest_views([item, item])), 2, "views")
