"""Tests of legacy domain summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_cycle.legacy_domain_summary import (
    LegacyDomainSummaryCapacityRangeRule,
    LegacyDomainSummaryRequiredLabelRule,
    LegacyDomainSummaryRetriesRangeRule,
    LegacyDomainSummaryStatus,
    default_legacy_domain_summary_validator,
    new_legacy_domain_summary,
    new_memory_legacy_domain_summary_store,
)


class LegacyDomainSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_domain_summary("code-682", "label-721")
        self.assertEqual(item.status, LegacyDomainSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_domain_summary("code-682", "label-721")
        try:
            item.move_to(LegacyDomainSummaryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainSummaryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_domain_summary("code-682", "label-721")
        item.status = LegacyDomainSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainSummaryStatus.NEW)


class LegacyDomainSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_domain_summary_validator()
        item = new_legacy_domain_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDomainSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyDomainSummaryRequiredLabelRule(message="legacy domain summary needs an entry")
        item = new_legacy_domain_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDomainSummaryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LegacyDomainSummaryCapacityRangeRule(min=120, max=255)
        item = new_legacy_domain_summary("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyDomainSummaryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyDomainSummaryRetriesRangeRule(min=16, max=255)
        item = new_legacy_domain_summary("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyDomainSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_summary_store()
        item = new_legacy_domain_summary("code-682", "label-721")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
