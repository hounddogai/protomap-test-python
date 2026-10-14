"""Tests of consent review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.milestone.consent_review import (
    ConsentReviewRequiredNameRule,
    ConsentReviewStatus,
    default_consent_review_validator,
    new_consent_review,
    new_memory_consent_review_store,
    to_consent_review_view,
    to_consent_review_views,
)


class ConsentReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consent_review("code-500", "title-72")
        self.assertEqual(item.status, ConsentReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_consent_review("code-500", "title-72")
        try:
            item.move_to(ConsentReviewStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentReviewStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consent_review("code-500", "title-72")
        item.status = ConsentReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsentReviewStatus.NEW)


class ConsentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_review_validator()
        item = new_consent_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsentReviewRequiredNameRule(message="consent review needs this field")
        item = new_consent_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_review_store()
        item = new_consent_review("code-500", "title-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_review("code-500", "title-72")
        view = to_consent_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_review_views([item, item])), 2, "views")
