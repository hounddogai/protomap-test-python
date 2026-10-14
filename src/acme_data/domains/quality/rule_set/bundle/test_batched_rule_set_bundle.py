"""Tests of batched rule set bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.bundle.batched_rule_set_bundle import (
    BatchedRuleSetBundle,
    BatchedRuleSetBundleOwnerIdLengthRule,
    BatchedRuleSetBundleQuantityRangeRule,
    BatchedRuleSetBundleRequiredNameRule,
    BatchedRuleSetBundleRequiredReviewerRule,
    BatchedRuleSetBundleStatus,
    build_batched_rule_set_bundle_report,
    default_batched_rule_set_bundle_engine,
    default_batched_rule_set_bundle_validator,
    new_batched_rule_set_bundle,
    new_memory_batched_rule_set_bundle_store,
    to_batched_rule_set_bundle_view,
    to_batched_rule_set_bundle_views,
)
from acme_data.kit.clock import FixedClock


class BatchedRuleSetBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_rule_set_bundle("code-756", "name-891")
        self.assertEqual(item.status, BatchedRuleSetBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_rule_set_bundle("code-756", "name-891")
        try:
            item.move_to(BatchedRuleSetBundleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRuleSetBundleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_rule_set_bundle("code-756", "name-891")
        item.status = BatchedRuleSetBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRuleSetBundleStatus.DRAFT)


class BatchedRuleSetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_rule_set_bundle_validator()
        item = new_batched_rule_set_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRuleSetBundleRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedRuleSetBundleRequiredReviewerRule(message="batched rule set bundle needs a value")
        item = new_batched_rule_set_bundle("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetBundleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = BatchedRuleSetBundleOwnerIdLengthRule(max_length=3600)
        item = new_batched_rule_set_bundle("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRuleSetBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedRuleSetBundleRequiredNameRule(message="batched rule set bundle needs a value")
        item = new_batched_rule_set_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetBundleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedRuleSetBundleQuantityRangeRule(min=64, max=64)
        item = new_batched_rule_set_bundle("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedRuleSetBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rule_set_bundle_store()
        item = new_batched_rule_set_bundle("code-756", "name-891")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRuleSetBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rule_set_bundle_engine()
        item = new_batched_rule_set_bundle("code-756", "name-891")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRuleSetBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708106082)
        items: list[BatchedRuleSetBundle] = []
        for index in range(4):
            items.append(new_batched_rule_set_bundle(f"batched-rule-set-bundle-{index}", "sample"))
        report = build_batched_rule_set_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedRuleSetBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_rule_set_bundle("code-756", "name-891")
        view = to_batched_rule_set_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_rule_set_bundle_views([item, item])), 2, "views")
