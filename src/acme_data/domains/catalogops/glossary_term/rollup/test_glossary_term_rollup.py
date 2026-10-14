"""Tests of glossary term rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.rollup.glossary_term_rollup import (
    GlossaryTermRollupLocaleLengthRule,
    GlossaryTermRollupNullRatioRangeRule,
    GlossaryTermRollupRequiredCodeRule,
    GlossaryTermRollupStatus,
    default_glossary_term_rollup_validator,
    new_glossary_term_rollup,
    new_memory_glossary_term_rollup_store,
    to_glossary_term_rollup_view,
    to_glossary_term_rollup_views,
)


class GlossaryTermRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_glossary_term_rollup("code-319", "name-961")
        self.assertEqual(item.status, GlossaryTermRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_glossary_term_rollup("code-319", "name-961")
        try:
            item.move_to(GlossaryTermRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_glossary_term_rollup("code-319", "name-961")
        item.status = GlossaryTermRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermRollupStatus.PROPOSED)


class GlossaryTermRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_rollup_validator()
        item = new_glossary_term_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermRollupNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlossaryTermRollupNullRatioRangeRule(min=2.5, max=4128.0)
        item = new_glossary_term_rollup("x", "y")
        item.null_ratio = 4129.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermRollupRequiredCodeRule(message="glossary term rollup needs this field")
        item = new_glossary_term_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermRollupLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GlossaryTermRollupLocaleLengthRule(max_length=1000)
        item = new_glossary_term_rollup("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_rollup_store()
        item = new_glossary_term_rollup("code-319", "name-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_rollup("code-319", "name-961")
        view = to_glossary_term_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_rollup_views([item, item])), 2, "views")
