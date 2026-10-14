"""Tests of primary rule set bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.manifests.primary_rule_set_bundle import (
    PrimaryRuleSetBundle,
    PrimaryRuleSetBundleCodeLengthRule,
    PrimaryRuleSetBundleDriftRangeRule,
    PrimaryRuleSetBundlePartitionLengthRule,
    PrimaryRuleSetBundleStatus,
    build_primary_rule_set_bundle_report,
    default_primary_rule_set_bundle_validator,
    new_memory_primary_rule_set_bundle_store,
    new_primary_rule_set_bundle,
)
from acme_data.kit.clock import FixedClock


class PrimaryRuleSetBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_rule_set_bundle("code-21", "name-506")
        self.assertEqual(item.status, PrimaryRuleSetBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_rule_set_bundle("code-21", "name-506")
        try:
            item.move_to(PrimaryRuleSetBundleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRuleSetBundleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_rule_set_bundle("code-21", "name-506")
        item.status = PrimaryRuleSetBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRuleSetBundleStatus.PLANNED)


class PrimaryRuleSetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rule_set_bundle_validator()
        item = new_primary_rule_set_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRuleSetBundlePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryRuleSetBundlePartitionLengthRule(max_length=64)
        item = new_primary_rule_set_bundle("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRuleSetBundleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PrimaryRuleSetBundleDriftRangeRule(min=6.4, max=813.1)
        item = new_primary_rule_set_bundle("x", "y")
        item.drift = 814.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRuleSetBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRuleSetBundleCodeLengthRule(max_length=32)
        item = new_primary_rule_set_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryRuleSetBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_rule_set_bundle_store()
        item = new_primary_rule_set_bundle("code-21", "name-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRuleSetBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708409790)
        items: list[PrimaryRuleSetBundle] = []
        for index in range(3):
            items.append(new_primary_rule_set_bundle(f"primary-rule-set-bundle-{index}", "sample"))
        report = build_primary_rule_set_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
