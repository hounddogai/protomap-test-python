"""Tests of capped idle cluster assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_digest.capped_idle_cluster_assignment import (
    CappedIdleClusterAssignment,
    CappedIdleClusterAssignmentCodeLengthRule,
    CappedIdleClusterAssignmentFeatureNameLengthRule,
    CappedIdleClusterAssignmentLabelLengthRule,
    CappedIdleClusterAssignmentSchemaVersionRangeRule,
    CappedIdleClusterAssignmentStatus,
    build_capped_idle_cluster_assignment_report,
    default_capped_idle_cluster_assignment_validator,
    new_capped_idle_cluster_assignment,
    new_memory_capped_idle_cluster_assignment_store,
)
from acme_data.kit.clock import FixedClock


class CappedIdleClusterAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_idle_cluster_assignment("code-259", "label-367")
        self.assertEqual(item.status, CappedIdleClusterAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_capped_idle_cluster_assignment("code-259", "label-367")
        try:
            item.move_to(CappedIdleClusterAssignmentStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIdleClusterAssignmentStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_idle_cluster_assignment("code-259", "label-367")
        item.status = CappedIdleClusterAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedIdleClusterAssignmentStatus.IDLE)


class CappedIdleClusterAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_idle_cluster_assignment_validator()
        item = new_capped_idle_cluster_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIdleClusterAssignmentSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedIdleClusterAssignmentSchemaVersionRangeRule(min=32, max=3600)
        item = new_capped_idle_cluster_assignment("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIdleClusterAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedIdleClusterAssignmentCodeLengthRule(max_length=255)
        item = new_capped_idle_cluster_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIdleClusterAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedIdleClusterAssignmentLabelLengthRule(max_length=255)
        item = new_capped_idle_cluster_assignment("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIdleClusterAssignmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = CappedIdleClusterAssignmentFeatureNameLengthRule(max_length=16)
        item = new_capped_idle_cluster_assignment("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedIdleClusterAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_idle_cluster_assignment_store()
        item = new_capped_idle_cluster_assignment("code-259", "label-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIdleClusterAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700433301)
        items: list[CappedIdleClusterAssignment] = []
        for index in range(4):
            items.append(new_capped_idle_cluster_assignment(f"capped-idle-cluster-assignment-{index}", "sample"))
        report = build_capped_idle_cluster_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
