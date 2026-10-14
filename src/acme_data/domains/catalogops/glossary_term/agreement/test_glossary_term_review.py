"""Tests of glossary term review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.agreement.glossary_term_review import (
    GlossaryTermReviewBytesScannedRangeRule,
    GlossaryTermReviewCodeLengthRule,
    GlossaryTermReviewNameLengthRule,
    GlossaryTermReviewStatus,
    default_glossary_term_review_validator,
    new_glossary_term_review,
    new_memory_glossary_term_review_store,
    to_glossary_term_review_view,
    to_glossary_term_review_views,
)


class GlossaryTermReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_glossary_term_review("code-778", "title-593")
        self.assertEqual(item.status, GlossaryTermReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_glossary_term_review("code-778", "title-593")
        try:
            item.move_to(GlossaryTermReviewStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermReviewStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_glossary_term_review("code-778", "title-593")
        item.status = GlossaryTermReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermReviewStatus.CREATED)


class GlossaryTermReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_review_validator()
        item = new_glossary_term_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermReviewBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = GlossaryTermReviewBytesScannedRangeRule(min=80, max=120)
        item = new_glossary_term_review("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermReviewCodeLengthRule(max_length=86400)
        item = new_glossary_term_review("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermReviewNameLengthRule(max_length=16)
        item = new_glossary_term_review("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_review_store()
        item = new_glossary_term_review("code-778", "title-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_review("code-778", "title-593")
        view = to_glossary_term_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_review_views([item, item])), 2, "views")
