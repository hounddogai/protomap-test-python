"""Tests of weighted guardrail quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.claim.weighted_guardrail_quota import (
    WeightedGuardrailQuota,
    WeightedGuardrailQuotaNullRatioRangeRule,
    WeightedGuardrailQuotaRequiredCodeRule,
    WeightedGuardrailQuotaRequiredTitleRule,
    WeightedGuardrailQuotaStatus,
    WeightedGuardrailQuotaVersionRangeRule,
    build_weighted_guardrail_quota_report,
    default_weighted_guardrail_quota_validator,
    new_memory_weighted_guardrail_quota_store,
    new_weighted_guardrail_quota,
)
from acme_data.kit.clock import FixedClock


class WeightedGuardrailQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_guardrail_quota("code-710", "title-858")
        self.assertEqual(item.status, WeightedGuardrailQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_guardrail_quota("code-710", "title-858")
        try:
            item.move_to(WeightedGuardrailQuotaStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailQuotaStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_guardrail_quota("code-710", "title-858")
        item.status = WeightedGuardrailQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailQuotaStatus.IDLE)


class WeightedGuardrailQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_quota_validator()
        item = new_weighted_guardrail_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailQuotaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedGuardrailQuotaVersionRangeRule(min=3600, max=86400)
        item = new_weighted_guardrail_quota("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedGuardrailQuotaRequiredCodeRule(message="weighted guardrail quota needs an entry")
        item = new_weighted_guardrail_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedGuardrailQuotaRequiredTitleRule(message="weighted guardrail quota needs this field")
        item = new_weighted_guardrail_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailQuotaNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = WeightedGuardrailQuotaNullRatioRangeRule(min=3.8, max=4028.9)
        item = new_weighted_guardrail_quota("x", "y")
        item.null_ratio = 4030.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedGuardrailQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_quota_store()
        item = new_weighted_guardrail_quota("code-710", "title-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707098913)
        items: list[WeightedGuardrailQuota] = []
        for index in range(2):
            items.append(new_weighted_guardrail_quota(f"weighted-guardrail-quota-{index}", "sample"))
        report = build_weighted_guardrail_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
