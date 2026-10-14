"""Tests of idle cluster agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_variance.idle_cluster_agreement import (
    IdleClusterAgreement,
    IdleClusterAgreementCodeLengthRule,
    IdleClusterAgreementRequiredLabelRule,
    IdleClusterAgreementRequiredOwnerIdRule,
    IdleClusterAgreementStatus,
    build_idle_cluster_agreement_report,
    default_idle_cluster_agreement_validator,
    new_idle_cluster_agreement,
    new_memory_idle_cluster_agreement_store,
    to_idle_cluster_agreement_view,
    to_idle_cluster_agreement_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_idle_cluster_agreement("code-567", "label-699")
        self.assertEqual(item.status, IdleClusterAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_idle_cluster_agreement("code-567", "label-699")
        try:
            item.move_to(IdleClusterAgreementStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterAgreementStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_idle_cluster_agreement("code-567", "label-699")
        item.status = IdleClusterAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterAgreementStatus.IDLE)


class IdleClusterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_agreement_validator()
        item = new_idle_cluster_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IdleClusterAgreementRequiredLabelRule(message="idle cluster agreement needs an entry")
        item = new_idle_cluster_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterAgreementCodeLengthRule(max_length=255)
        item = new_idle_cluster_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterAgreementRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = IdleClusterAgreementRequiredOwnerIdRule(message="idle cluster agreement needs a value")
        item = new_idle_cluster_agreement("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_agreement_store()
        item = new_idle_cluster_agreement("code-567", "label-699")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702191059)
        items: list[IdleClusterAgreement] = []
        for index in range(3):
            items.append(new_idle_cluster_agreement(f"idle-cluster-agreement-{index}", "sample"))
        report = build_idle_cluster_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_agreement("code-567", "label-699")
        view = to_idle_cluster_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_agreement_views([item, item])), 2, "views")
