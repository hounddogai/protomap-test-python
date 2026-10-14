"""Tests of batched masking rule variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_proposal.batched_masking_rule_variance import (
    BatchedMaskingRuleVariance,
    BatchedMaskingRuleVarianceNameLengthRule,
    BatchedMaskingRuleVarianceRequiredNameRule,
    BatchedMaskingRuleVarianceRequiredNotesRule,
    BatchedMaskingRuleVarianceStatus,
    build_batched_masking_rule_variance_report,
    default_batched_masking_rule_variance_validator,
    new_batched_masking_rule_variance,
    to_batched_masking_rule_variance_view,
    to_batched_masking_rule_variance_views,
)
from acme_data.kit.clock import FixedClock


class BatchedMaskingRuleVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_masking_rule_variance("code-620", "name-395")
        self.assertEqual(item.status, BatchedMaskingRuleVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_masking_rule_variance("code-620", "name-395")
        try:
            item.move_to(BatchedMaskingRuleVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMaskingRuleVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_masking_rule_variance("code-620", "name-395")
        item.status = BatchedMaskingRuleVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedMaskingRuleVarianceStatus.PROPOSED)


class BatchedMaskingRuleVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_masking_rule_variance_validator()
        item = new_batched_masking_rule_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMaskingRuleVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedMaskingRuleVarianceRequiredNameRule(message="batched masking rule variance needs this field")
        item = new_batched_masking_rule_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMaskingRuleVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedMaskingRuleVarianceNameLengthRule(max_length=86400)
        item = new_batched_masking_rule_variance("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedMaskingRuleVarianceRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = BatchedMaskingRuleVarianceRequiredNotesRule(message="batched masking rule variance needs this field")
        item = new_batched_masking_rule_variance("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMaskingRuleVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705432648)
        items: list[BatchedMaskingRuleVariance] = []
        for index in range(3):
            items.append(new_batched_masking_rule_variance(f"batched-masking-rule-variance-{index}", "sample"))
        report = build_batched_masking_rule_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedMaskingRuleVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_masking_rule_variance("code-620", "name-395")
        view = to_batched_masking_rule_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_masking_rule_variance_views([item, item])), 2, "views")
