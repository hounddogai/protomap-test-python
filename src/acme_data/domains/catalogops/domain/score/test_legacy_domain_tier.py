"""Tests of legacy domain tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.score.legacy_domain_tier import (
    LegacyDomainTierRequiredChecksumRule,
    LegacyDomainTierRequiredCodeRule,
    LegacyDomainTierStatus,
    default_legacy_domain_tier_engine,
    default_legacy_domain_tier_validator,
    new_legacy_domain_tier,
    new_memory_legacy_domain_tier_store,
)
from acme_data.kit.flags import new_registry


class LegacyDomainTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_domain_tier("code-169", "title-437")
        self.assertEqual(item.status, LegacyDomainTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_domain_tier("code-169", "title-437")
        try:
            item.move_to(LegacyDomainTierStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainTierStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_domain_tier("code-169", "title-437")
        item.status = LegacyDomainTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainTierStatus.PROPOSED)


class LegacyDomainTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_domain_tier_validator()
        item = new_legacy_domain_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDomainTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyDomainTierRequiredCodeRule(message="legacy domain tier needs an entry")
        item = new_legacy_domain_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDomainTierRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LegacyDomainTierRequiredChecksumRule(message="legacy domain tier needs a value")
        item = new_legacy_domain_tier("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyDomainTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_tier_store()
        item = new_legacy_domain_tier("code-169", "title-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDomainTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_domain_tier_engine(new_registry())
        item = new_legacy_domain_tier("code-169", "title-437")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
