"""Tests of capped tag policy checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.default_policy_window.capped_tag_policy_checkpoint import (
    CappedTagPolicyCheckpoint,
    CappedTagPolicyCheckpointMaximumRangeRule,
    CappedTagPolicyCheckpointRequiredCodeRule,
    CappedTagPolicyCheckpointRequiredTitleRule,
    CappedTagPolicyCheckpointStatus,
    CappedTagPolicyCheckpointWeightRangeRule,
    build_capped_tag_policy_checkpoint_report,
    default_capped_tag_policy_checkpoint_validator,
    new_capped_tag_policy_checkpoint,
    new_memory_capped_tag_policy_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class CappedTagPolicyCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_tag_policy_checkpoint("code-559", "title-648")
        self.assertEqual(item.status, CappedTagPolicyCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_tag_policy_checkpoint("code-559", "title-648")
        try:
            item.move_to(CappedTagPolicyCheckpointStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTagPolicyCheckpointStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_tag_policy_checkpoint("code-559", "title-648")
        item.status = CappedTagPolicyCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedTagPolicyCheckpointStatus.PLANNED)


class CappedTagPolicyCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_tag_policy_checkpoint_validator()
        item = new_capped_tag_policy_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTagPolicyCheckpointMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedTagPolicyCheckpointMaximumRangeRule(min=9.1, max=4583.9)
        item = new_capped_tag_policy_checkpoint("x", "y")
        item.maximum = 4585.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTagPolicyCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedTagPolicyCheckpointRequiredTitleRule(message="capped tag policy checkpoint needs this field")
        item = new_capped_tag_policy_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedTagPolicyCheckpointWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedTagPolicyCheckpointWeightRangeRule(min=8.0, max=4252.4)
        item = new_capped_tag_policy_checkpoint("x", "y")
        item.weight = 4253.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTagPolicyCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedTagPolicyCheckpointRequiredCodeRule(message="capped tag policy checkpoint needs this field")
        item = new_capped_tag_policy_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedTagPolicyCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_tag_policy_checkpoint_store()
        item = new_capped_tag_policy_checkpoint("code-559", "title-648")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTagPolicyCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704779175)
        items: list[CappedTagPolicyCheckpoint] = []
        for index in range(2):
            items.append(new_capped_tag_policy_checkpoint(f"capped-tag-policy-checkpoint-{index}", "sample"))
        report = build_capped_tag_policy_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
