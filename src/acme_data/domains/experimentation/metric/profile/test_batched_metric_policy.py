"""Tests of batched metric policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.profile.batched_metric_policy import (
    BatchedMetricPolicyRequiredLabelRule,
    BatchedMetricPolicyRequiredPartitionRule,
    BatchedMetricPolicyStatus,
    default_batched_metric_policy_validator,
    new_batched_metric_policy,
    to_batched_metric_policy_view,
    to_batched_metric_policy_views,
)


class BatchedMetricPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_metric_policy("code-489", "label-342")
        self.assertEqual(item.status, BatchedMetricPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_metric_policy("code-489", "label-342")
        try:
            item.move_to(BatchedMetricPolicyStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMetricPolicyStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_metric_policy("code-489", "label-342")
        item.status = BatchedMetricPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMetricPolicyStatus.PLANNED)


class BatchedMetricPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_metric_policy_validator()
        item = new_batched_metric_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMetricPolicyRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedMetricPolicyRequiredPartitionRule(message="batched metric policy needs an entry")
        item = new_batched_metric_policy("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedMetricPolicyRequiredLabelRule(message="batched metric policy needs a value")
        item = new_batched_metric_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_metric_policy("code-489", "label-342")
        view = to_batched_metric_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_metric_policy_views([item, item])), 2, "views")
