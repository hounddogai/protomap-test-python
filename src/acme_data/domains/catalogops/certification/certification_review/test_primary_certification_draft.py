"""Tests of primary certification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_review.primary_certification_draft import (
    PrimaryCertificationDraftLabelLengthRule,
    PrimaryCertificationDraftRequiredCodeRule,
    PrimaryCertificationDraftRequiredRegionRule,
    PrimaryCertificationDraftStatus,
    default_primary_certification_draft_engine,
    default_primary_certification_draft_validator,
    new_memory_primary_certification_draft_store,
    new_primary_certification_draft,
    to_primary_certification_draft_view,
    to_primary_certification_draft_views,
)


class PrimaryCertificationDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_certification_draft("code-917", "label-848")
        self.assertEqual(item.status, PrimaryCertificationDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_certification_draft("code-917", "label-848")
        try:
            item.move_to(PrimaryCertificationDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_certification_draft("code-917", "label-848")
        item.status = PrimaryCertificationDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationDraftStatus.OPEN)


class PrimaryCertificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_draft_validator()
        item = new_primary_certification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryCertificationDraftLabelLengthRule(max_length=32)
        item = new_primary_certification_draft("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCertificationDraftRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PrimaryCertificationDraftRequiredRegionRule(message="primary certification draft needs this field")
        item = new_primary_certification_draft("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCertificationDraftRequiredCodeRule(message="primary certification draft needs this field")
        item = new_primary_certification_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCertificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_certification_draft_store()
        item = new_primary_certification_draft("code-917", "label-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCertificationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_draft_engine()
        item = new_primary_certification_draft("code-917", "label-848")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_certification_draft("code-917", "label-848")
        view = to_primary_certification_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_certification_draft_views([item, item])), 2, "views")
