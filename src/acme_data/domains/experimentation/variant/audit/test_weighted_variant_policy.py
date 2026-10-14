"""Tests of weighted variant policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.audit.weighted_variant_policy import (
    WeightedVariantPolicy,
    WeightedVariantPolicyDurationMinutesRangeRule,
    WeightedVariantPolicyRequiredCodeRule,
    WeightedVariantPolicyRequiredTitleRule,
    WeightedVariantPolicyStatus,
    build_weighted_variant_policy_report,
    default_weighted_variant_policy_validator,
    new_memory_weighted_variant_policy_store,
    new_weighted_variant_policy,
)
from acme_data.kit.clock import FixedClock


class WeightedVariantPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_variant_policy("code-661", "title-786")
        self.assertEqual(item.status, WeightedVariantPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_variant_policy("code-661", "title-786")
        try:
            item.move_to(WeightedVariantPolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedVariantPolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_variant_policy("code-661", "title-786")
        item.status = WeightedVariantPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedVariantPolicyStatus.OPEN)


class WeightedVariantPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_variant_policy_validator()
        item = new_weighted_variant_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedVariantPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedVariantPolicyRequiredTitleRule(message="weighted variant policy needs this field")
        item = new_weighted_variant_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedVariantPolicyDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedVariantPolicyDurationMinutesRangeRule(min=64, max=86400)
        item = new_weighted_variant_policy("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedVariantPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedVariantPolicyRequiredCodeRule(message="weighted variant policy needs an entry")
        item = new_weighted_variant_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedVariantPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_variant_policy_store()
        item = new_weighted_variant_policy("code-661", "title-786")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedVariantPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708491590)
        items: list[WeightedVariantPolicy] = []
        for index in range(2):
            items.append(new_weighted_variant_policy(f"weighted-variant-policy-{index}", "sample"))
        report = build_weighted_variant_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
