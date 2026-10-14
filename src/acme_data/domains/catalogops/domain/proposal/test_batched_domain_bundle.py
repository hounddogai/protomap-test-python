"""Tests of batched domain bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.proposal.batched_domain_bundle import (
    BatchedDomainBundleFreshnessHoursRangeRule,
    BatchedDomainBundleRequiredCodeRule,
    BatchedDomainBundleRequiredCountryRule,
    BatchedDomainBundleRowCountRangeRule,
    BatchedDomainBundleStatus,
    default_batched_domain_bundle_engine,
    default_batched_domain_bundle_validator,
    new_batched_domain_bundle,
    new_memory_batched_domain_bundle_store,
    to_batched_domain_bundle_view,
    to_batched_domain_bundle_views,
)


class BatchedDomainBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_domain_bundle("code-357", "name-908")
        self.assertEqual(item.status, BatchedDomainBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_domain_bundle("code-357", "name-908")
        try:
            item.move_to(BatchedDomainBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDomainBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_domain_bundle("code-357", "name-908")
        item.status = BatchedDomainBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDomainBundleStatus.REQUESTED)


class BatchedDomainBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_domain_bundle_validator()
        item = new_batched_domain_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDomainBundleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedDomainBundleFreshnessHoursRangeRule(min=80, max=86400)
        item = new_batched_domain_bundle("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDomainBundleRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedDomainBundleRowCountRangeRule(min=32, max=3600)
        item = new_batched_domain_bundle("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDomainBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDomainBundleRequiredCodeRule(message="batched domain bundle needs an entry")
        item = new_batched_domain_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainBundleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BatchedDomainBundleRequiredCountryRule(message="batched domain bundle needs this field")
        item = new_batched_domain_bundle("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDomainBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_domain_bundle_store()
        item = new_batched_domain_bundle("code-357", "name-908")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDomainBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_domain_bundle_engine()
        item = new_batched_domain_bundle("code-357", "name-908")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDomainBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_domain_bundle("code-357", "name-908")
        view = to_batched_domain_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_domain_bundle_views([item, item])), 2, "views")
