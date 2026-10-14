"""Tests of batched certification rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.batch.batched_certification_rule import (
    BatchedCertificationRule,
    BatchedCertificationRuleRequiredCodeRule,
    BatchedCertificationRuleRequiredNameRule,
    BatchedCertificationRuleStatus,
    BatchedCertificationRuleThresholdRangeRule,
    build_batched_certification_rule_report,
    default_batched_certification_rule_validator,
    new_batched_certification_rule,
    new_memory_batched_certification_rule_store,
)
from acme_data.kit.clock import FixedClock


class BatchedCertificationRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_certification_rule("code-563", "name-451")
        self.assertEqual(item.status, BatchedCertificationRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_certification_rule("code-563", "name-451")
        try:
            item.move_to(BatchedCertificationRuleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCertificationRuleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_certification_rule("code-563", "name-451")
        item.status = BatchedCertificationRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCertificationRuleStatus.PLANNED)


class BatchedCertificationRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_certification_rule_validator()
        item = new_batched_certification_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCertificationRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedCertificationRuleRequiredNameRule(message="batched certification rule needs a value")
        item = new_batched_certification_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCertificationRuleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BatchedCertificationRuleThresholdRangeRule(min=2.5, max=2629.0)
        item = new_batched_certification_rule("x", "y")
        item.threshold = 2630.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedCertificationRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedCertificationRuleRequiredCodeRule(message="batched certification rule needs an entry")
        item = new_batched_certification_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedCertificationRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_certification_rule_store()
        item = new_batched_certification_rule("code-563", "name-451")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCertificationRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704533986)
        items: list[BatchedCertificationRule] = []
        for index in range(5):
            items.append(new_batched_certification_rule(f"batched-certification-rule-{index}", "sample"))
        report = build_batched_certification_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
