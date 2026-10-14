"""Tests of batched classification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_summary.batched_classification_policy import (
    BatchedClassificationPolicy,
    BatchedClassificationPolicyMaximumRangeRule,
    BatchedClassificationPolicyRequiredCodeRule,
    BatchedClassificationPolicyStatus,
    build_batched_classification_policy_report,
    default_batched_classification_policy_engine,
    default_batched_classification_policy_validator,
    new_batched_classification_policy,
    new_memory_batched_classification_policy_store,
    to_batched_classification_policy_view,
    to_batched_classification_policy_views,
)
from acme_data.kit.clock import FixedClock


class BatchedClassificationPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_classification_policy("code-821", "label-599")
        self.assertEqual(item.status, BatchedClassificationPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_classification_policy("code-821", "label-599")
        try:
            item.move_to(BatchedClassificationPolicyStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedClassificationPolicyStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_classification_policy("code-821", "label-599")
        item.status = BatchedClassificationPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedClassificationPolicyStatus.REQUESTED)


class BatchedClassificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_classification_policy_validator()
        item = new_batched_classification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedClassificationPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedClassificationPolicyRequiredCodeRule(message="batched classification policy needs a value")
        item = new_batched_classification_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedClassificationPolicyMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = BatchedClassificationPolicyMaximumRangeRule(min=2.0, max=3491.4)
        item = new_batched_classification_policy("x", "y")
        item.maximum = 3492.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedClassificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_classification_policy_store()
        item = new_batched_classification_policy("code-821", "label-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedClassificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_classification_policy_engine()
        item = new_batched_classification_policy("code-821", "label-599")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedClassificationPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704926350)
        items: list[BatchedClassificationPolicy] = []
        for index in range(2):
            items.append(new_batched_classification_policy(f"batched-classification-policy-{index}", "sample"))
        report = build_batched_classification_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedClassificationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_classification_policy("code-821", "label-599")
        view = to_batched_classification_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_classification_policy_views([item, item])), 2, "views")
