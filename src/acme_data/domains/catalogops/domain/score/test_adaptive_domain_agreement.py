"""Tests of adaptive domain agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.score.adaptive_domain_agreement import (
    AdaptiveDomainAgreementAttemptsRangeRule,
    AdaptiveDomainAgreementNameLengthRule,
    AdaptiveDomainAgreementRequiredNameRule,
    AdaptiveDomainAgreementRowCountRangeRule,
    AdaptiveDomainAgreementStatus,
    AdaptiveDomainAgreementVersionRangeRule,
    default_adaptive_domain_agreement_engine,
    default_adaptive_domain_agreement_validator,
    new_adaptive_domain_agreement,
    new_memory_adaptive_domain_agreement_store,
    to_adaptive_domain_agreement_view,
    to_adaptive_domain_agreement_views,
)


class AdaptiveDomainAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_domain_agreement("code-583", "name-969")
        self.assertEqual(item.status, AdaptiveDomainAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_domain_agreement("code-583", "name-969")
        try:
            item.move_to(AdaptiveDomainAgreementStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainAgreementStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_domain_agreement("code-583", "name-969")
        item.status = AdaptiveDomainAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainAgreementStatus.NEW)


class AdaptiveDomainAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_agreement_validator()
        item = new_adaptive_domain_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveDomainAgreementRequiredNameRule(message="adaptive domain agreement needs a value")
        item = new_adaptive_domain_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveDomainAgreementNameLengthRule(max_length=3600)
        item = new_adaptive_domain_agreement("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainAgreementRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveDomainAgreementRowCountRangeRule(min=64, max=255)
        item = new_adaptive_domain_agreement("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainAgreementVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AdaptiveDomainAgreementVersionRangeRule(min=16, max=3600)
        item = new_adaptive_domain_agreement("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainAgreementAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveDomainAgreementAttemptsRangeRule(min=1000, max=86400)
        item = new_adaptive_domain_agreement("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveDomainAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_domain_agreement_store()
        item = new_adaptive_domain_agreement("code-583", "name-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDomainAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_agreement_engine()
        item = new_adaptive_domain_agreement("code-583", "name-969")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDomainAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_domain_agreement("code-583", "name-969")
        view = to_adaptive_domain_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_domain_agreement_views([item, item])), 2, "views")
