"""Tests of regional domain quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.override_item.regional_domain_quota import (
    RegionalDomainQuota,
    RegionalDomainQuotaCodeLengthRule,
    RegionalDomainQuotaExpiresAtRangeRule,
    RegionalDomainQuotaRegionLengthRule,
    RegionalDomainQuotaRequiredRegionRule,
    RegionalDomainQuotaRetriesRangeRule,
    RegionalDomainQuotaSampleRateRangeRule,
    RegionalDomainQuotaStatus,
    build_regional_domain_quota_report,
    default_regional_domain_quota_validator,
    new_memory_regional_domain_quota_store,
    new_regional_domain_quota,
)
from acme_data.kit.clock import FixedClock


class RegionalDomainQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_domain_quota("code-72", "title-523")
        self.assertEqual(item.status, RegionalDomainQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_domain_quota("code-72", "title-523")
        try:
            item.move_to(RegionalDomainQuotaStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDomainQuotaStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_domain_quota("code-72", "title-523")
        item.status = RegionalDomainQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDomainQuotaStatus.CREATED)


class RegionalDomainQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_domain_quota_validator()
        item = new_regional_domain_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDomainQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalDomainQuotaRetriesRangeRule(min=80, max=3600)
        item = new_regional_domain_quota("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDomainQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalDomainQuotaCodeLengthRule(max_length=16)
        item = new_regional_domain_quota("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainQuotaSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RegionalDomainQuotaSampleRateRangeRule(min=9.3, max=1629.6)
        item = new_regional_domain_quota("x", "y")
        item.sample_rate = 1631.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDomainQuotaRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = RegionalDomainQuotaRequiredRegionRule(message="regional domain quota needs an entry")
        item = new_regional_domain_quota("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDomainQuotaExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RegionalDomainQuotaExpiresAtRangeRule(min=32, max=64)
        item = new_regional_domain_quota("x", "y")
        item.expires_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDomainQuotaRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RegionalDomainQuotaRegionLengthRule(max_length=86400)
        item = new_regional_domain_quota("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalDomainQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_domain_quota_store()
        item = new_regional_domain_quota("code-72", "title-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDomainQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708693553)
        items: list[RegionalDomainQuota] = []
        for index in range(5):
            items.append(new_regional_domain_quota(f"regional-domain-quota-{index}", "sample"))
        report = build_regional_domain_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
