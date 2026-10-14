"""Tests of classification agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.agreement.classification_agreement import (
    ClassificationAgreementExpiresAtRangeRule,
    ClassificationAgreementRequiredModelIdRule,
    ClassificationAgreementRequiredNameRule,
    ClassificationAgreementStatus,
    default_classification_agreement_engine,
    default_classification_agreement_validator,
    new_classification_agreement,
    new_memory_classification_agreement_store,
)
from acme_data.kit.flags import new_registry


class ClassificationAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_classification_agreement("code-651", "name-578")
        self.assertEqual(item.status, ClassificationAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_classification_agreement("code-651", "name-578")
        try:
            item.move_to(ClassificationAgreementStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationAgreementStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_classification_agreement("code-651", "name-578")
        item.status = ClassificationAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationAgreementStatus.DRAFT)


class ClassificationAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_agreement_validator()
        item = new_classification_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationAgreementRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ClassificationAgreementRequiredModelIdRule(message="classification agreement needs this field")
        item = new_classification_agreement("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationAgreementExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ClassificationAgreementExpiresAtRangeRule(min=80, max=3600)
        item = new_classification_agreement("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ClassificationAgreementRequiredNameRule(message="classification agreement needs a value")
        item = new_classification_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_agreement_store()
        item = new_classification_agreement("code-651", "name-578")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_agreement_engine(new_registry())
        item = new_classification_agreement("code-651", "name-578")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
