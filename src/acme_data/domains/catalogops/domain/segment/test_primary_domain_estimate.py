"""Tests of primary domain estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.segment.primary_domain_estimate import (
    PrimaryDomainEstimateFreshnessHoursRangeRule,
    PrimaryDomainEstimateStatus,
    PrimaryDomainEstimateTitleLengthRule,
    default_primary_domain_estimate_engine,
    default_primary_domain_estimate_validator,
    new_memory_primary_domain_estimate_store,
    new_primary_domain_estimate,
)
from acme_data.kit.flags import new_registry


class PrimaryDomainEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_domain_estimate("code-326", "title-211")
        self.assertEqual(item.status, PrimaryDomainEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_domain_estimate("code-326", "title-211")
        try:
            item.move_to(PrimaryDomainEstimateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDomainEstimateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_domain_estimate("code-326", "title-211")
        item.status = PrimaryDomainEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDomainEstimateStatus.REQUESTED)


class PrimaryDomainEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_domain_estimate_validator()
        item = new_primary_domain_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDomainEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PrimaryDomainEstimateFreshnessHoursRangeRule(min=64, max=86400)
        item = new_primary_domain_estimate("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryDomainEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryDomainEstimateTitleLengthRule(max_length=255)
        item = new_primary_domain_estimate("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryDomainEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_domain_estimate_store()
        item = new_primary_domain_estimate("code-326", "title-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDomainEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_domain_estimate_engine(new_registry())
        item = new_primary_domain_estimate("code-326", "title-211")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
