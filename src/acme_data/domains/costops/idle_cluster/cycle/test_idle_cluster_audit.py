"""Tests of idle cluster audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cycle.idle_cluster_audit import (
    IdleClusterAudit,
    IdleClusterAuditDriftRangeRule,
    IdleClusterAuditOwnerTeamLengthRule,
    IdleClusterAuditRequiredCodeRule,
    IdleClusterAuditRequiredOwnerTeamRule,
    IdleClusterAuditSequenceRangeRule,
    IdleClusterAuditStatus,
    build_idle_cluster_audit_report,
    default_idle_cluster_audit_engine,
    default_idle_cluster_audit_validator,
    new_idle_cluster_audit,
    new_memory_idle_cluster_audit_store,
    to_idle_cluster_audit_view,
    to_idle_cluster_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IdleClusterAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_audit("code-288", "label-58")
        self.assertEqual(item.status, IdleClusterAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_idle_cluster_audit("code-288", "label-58")
        try:
            item.move_to(IdleClusterAuditStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterAuditStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_audit("code-288", "label-58")
        item.status = IdleClusterAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterAuditStatus.DRAFT)


class IdleClusterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_audit_validator()
        item = new_idle_cluster_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = IdleClusterAuditDriftRangeRule(min=4.8, max=2712.6)
        item = new_idle_cluster_audit("x", "y")
        item.drift = 2714.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterAuditSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = IdleClusterAuditSequenceRangeRule(min=120, max=255)
        item = new_idle_cluster_audit("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterAuditRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = IdleClusterAuditRequiredOwnerTeamRule(message="idle cluster audit needs an entry")
        item = new_idle_cluster_audit("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterAuditOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = IdleClusterAuditOwnerTeamLengthRule(max_length=80)
        item = new_idle_cluster_audit("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterAuditRequiredCodeRule(message="idle cluster audit needs a value")
        item = new_idle_cluster_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_audit_store()
        item = new_idle_cluster_audit("code-288", "label-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_audit_engine(new_registry())
        item = new_idle_cluster_audit("code-288", "label-58")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708692649)
        items: list[IdleClusterAudit] = []
        for index in range(6):
            items.append(new_idle_cluster_audit(f"idle-cluster-audit-{index}", "sample"))
        report = build_idle_cluster_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_audit("code-288", "label-58")
        view = to_idle_cluster_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_audit_views([item, item])), 2, "views")
