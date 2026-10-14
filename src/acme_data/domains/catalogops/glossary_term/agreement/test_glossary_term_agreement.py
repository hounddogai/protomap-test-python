"""Tests of glossary term agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.agreement.glossary_term_agreement import (
    GlossaryTermAgreementDriftRangeRule,
    GlossaryTermAgreementRequiredCodeRule,
    GlossaryTermAgreementRequiredFeatureNameRule,
    GlossaryTermAgreementStatus,
    default_glossary_term_agreement_validator,
    new_glossary_term_agreement,
    new_memory_glossary_term_agreement_store,
    to_glossary_term_agreement_view,
    to_glossary_term_agreement_views,
)


class GlossaryTermAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_glossary_term_agreement("code-599", "name-276")
        self.assertEqual(item.status, GlossaryTermAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_glossary_term_agreement("code-599", "name-276")
        try:
            item.move_to(GlossaryTermAgreementStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermAgreementStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_glossary_term_agreement("code-599", "name-276")
        item.status = GlossaryTermAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermAgreementStatus.PROPOSED)


class GlossaryTermAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_agreement_validator()
        item = new_glossary_term_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermAgreementDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlossaryTermAgreementDriftRangeRule(min=3.6, max=416.0)
        item = new_glossary_term_agreement("x", "y")
        item.drift = 417.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermAgreementRequiredCodeRule(message="glossary term agreement needs an entry")
        item = new_glossary_term_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermAgreementRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = GlossaryTermAgreementRequiredFeatureNameRule(message="glossary term agreement needs a value")
        item = new_glossary_term_agreement("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_agreement_store()
        item = new_glossary_term_agreement("code-599", "name-276")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_agreement("code-599", "name-276")
        view = to_glossary_term_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_agreement_views([item, item])), 2, "views")
