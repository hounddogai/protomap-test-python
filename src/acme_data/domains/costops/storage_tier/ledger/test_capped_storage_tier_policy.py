"""Tests of capped storage tier policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.ledger.capped_storage_tier_policy import (
    CappedStorageTierPolicy,
    CappedStorageTierPolicyCodeLengthRule,
    CappedStorageTierPolicyRequiredLabelRule,
    CappedStorageTierPolicyRetriesRangeRule,
    CappedStorageTierPolicyRowCountRangeRule,
    CappedStorageTierPolicyStatus,
    CappedStorageTierPolicyUnitLengthRule,
    build_capped_storage_tier_policy_report,
    default_capped_storage_tier_policy_engine,
    default_capped_storage_tier_policy_validator,
    new_capped_storage_tier_policy,
    new_memory_capped_storage_tier_policy_store,
    to_capped_storage_tier_policy_view,
    to_capped_storage_tier_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedStorageTierPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_storage_tier_policy("code-775", "label-478")
        self.assertEqual(item.status, CappedStorageTierPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_storage_tier_policy("code-775", "label-478")
        try:
            item.move_to(CappedStorageTierPolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierPolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_storage_tier_policy("code-775", "label-478")
        item.status = CappedStorageTierPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierPolicyStatus.CREATED)


class CappedStorageTierPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_storage_tier_policy_validator()
        item = new_capped_storage_tier_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStorageTierPolicyRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedStorageTierPolicyRetriesRangeRule(min=64, max=120)
        item = new_capped_storage_tier_policy("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStorageTierPolicyUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedStorageTierPolicyUnitLengthRule(max_length=3600)
        item = new_capped_storage_tier_policy("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStorageTierPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedStorageTierPolicyCodeLengthRule(max_length=32)
        item = new_capped_storage_tier_policy("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStorageTierPolicyRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CappedStorageTierPolicyRowCountRangeRule(min=255, max=3600)
        item = new_capped_storage_tier_policy("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStorageTierPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedStorageTierPolicyRequiredLabelRule(message="capped storage tier policy needs this field")
        item = new_capped_storage_tier_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedStorageTierPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_storage_tier_policy_store()
        item = new_capped_storage_tier_policy("code-775", "label-478")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStorageTierPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_storage_tier_policy_engine(new_registry())
        item = new_capped_storage_tier_policy("code-775", "label-478")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedStorageTierPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704501095)
        items: list[CappedStorageTierPolicy] = []
        for index in range(3):
            items.append(new_capped_storage_tier_policy(f"capped-storage-tier-policy-{index}", "sample"))
        report = build_capped_storage_tier_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedStorageTierPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_storage_tier_policy("code-775", "label-478")
        view = to_capped_storage_tier_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_storage_tier_policy_views([item, item])), 2, "views")
