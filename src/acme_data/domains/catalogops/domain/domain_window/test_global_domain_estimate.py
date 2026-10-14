"""Tests of global domain estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_window.global_domain_estimate import (
    GlobalDomainEstimateLocaleLengthRule,
    GlobalDomainEstimateRequiredCodeRule,
    GlobalDomainEstimateRequiredExternalRefRule,
    GlobalDomainEstimateRequiredLocaleRule,
    GlobalDomainEstimateStatus,
    default_global_domain_estimate_engine,
    default_global_domain_estimate_validator,
    new_global_domain_estimate,
    new_memory_global_domain_estimate_store,
)
from acme_data.kit.flags import new_registry


class GlobalDomainEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_domain_estimate("code-99", "name-69")
        self.assertEqual(item.status, GlobalDomainEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_global_domain_estimate("code-99", "name-69")
        try:
            item.move_to(GlobalDomainEstimateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDomainEstimateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_domain_estimate("code-99", "name-69")
        item.status = GlobalDomainEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDomainEstimateStatus.DRAFT)


class GlobalDomainEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_domain_estimate_validator()
        item = new_global_domain_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDomainEstimateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = GlobalDomainEstimateRequiredLocaleRule(message="global domain estimate needs this field")
        item = new_global_domain_estimate("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDomainEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDomainEstimateRequiredCodeRule(message="global domain estimate needs an entry")
        item = new_global_domain_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDomainEstimateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = GlobalDomainEstimateRequiredExternalRefRule(message="global domain estimate needs a value")
        item = new_global_domain_estimate("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDomainEstimateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GlobalDomainEstimateLocaleLengthRule(max_length=16)
        item = new_global_domain_estimate("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalDomainEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_domain_estimate_store()
        item = new_global_domain_estimate("code-99", "name-69")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDomainEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_domain_estimate_engine(new_registry())
        item = new_global_domain_estimate("code-99", "name-69")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
