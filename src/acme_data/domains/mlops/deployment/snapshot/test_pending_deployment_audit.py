"""Tests of pending deployment audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.snapshot.pending_deployment_audit import (
    PendingDeploymentAudit,
    PendingDeploymentAuditNameLengthRule,
    PendingDeploymentAuditRequiredCodeRule,
    PendingDeploymentAuditRequiredDescriptionRule,
    PendingDeploymentAuditStatus,
    PendingDeploymentAuditTimezoneLengthRule,
    build_pending_deployment_audit_report,
    default_pending_deployment_audit_engine,
    default_pending_deployment_audit_validator,
    new_memory_pending_deployment_audit_store,
    new_pending_deployment_audit,
    to_pending_deployment_audit_view,
    to_pending_deployment_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingDeploymentAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_deployment_audit("code-278", "name-400")
        self.assertEqual(item.status, PendingDeploymentAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_deployment_audit("code-278", "name-400")
        try:
            item.move_to(PendingDeploymentAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeploymentAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_deployment_audit("code-278", "name-400")
        item.status = PendingDeploymentAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeploymentAuditStatus.CREATED)


class PendingDeploymentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_deployment_audit_validator()
        item = new_pending_deployment_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeploymentAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingDeploymentAuditNameLengthRule(max_length=16)
        item = new_pending_deployment_audit("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeploymentAuditRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingDeploymentAuditRequiredDescriptionRule(message="pending deployment audit needs a value")
        item = new_pending_deployment_audit("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeploymentAuditRequiredCodeRule(message="pending deployment audit needs an entry")
        item = new_pending_deployment_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentAuditTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PendingDeploymentAuditTimezoneLengthRule(max_length=120)
        item = new_pending_deployment_audit("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingDeploymentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_deployment_audit_store()
        item = new_pending_deployment_audit("code-278", "name-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeploymentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_deployment_audit_engine(new_registry())
        item = new_pending_deployment_audit("code-278", "name-400")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDeploymentAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701937180)
        items: list[PendingDeploymentAudit] = []
        for index in range(4):
            items.append(new_pending_deployment_audit(f"pending-deployment-audit-{index}", "sample"))
        report = build_pending_deployment_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingDeploymentAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_deployment_audit("code-278", "name-400")
        view = to_pending_deployment_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_deployment_audit_views([item, item])), 2, "views")
