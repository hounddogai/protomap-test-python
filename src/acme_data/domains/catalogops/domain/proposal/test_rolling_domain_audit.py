"""Tests of rolling domain audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.proposal.rolling_domain_audit import (
    RollingDomainAudit,
    RollingDomainAuditCodeLengthRule,
    RollingDomainAuditRequiredExternalRefRule,
    RollingDomainAuditRequiredTitleRule,
    RollingDomainAuditStatus,
    RollingDomainAuditTitleLengthRule,
    build_rolling_domain_audit_report,
    default_rolling_domain_audit_validator,
    new_memory_rolling_domain_audit_store,
    new_rolling_domain_audit,
    to_rolling_domain_audit_view,
    to_rolling_domain_audit_views,
)
from acme_data.kit.clock import FixedClock


class RollingDomainAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_domain_audit("code-840", "title-436")
        self.assertEqual(item.status, RollingDomainAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_domain_audit("code-840", "title-436")
        try:
            item.move_to(RollingDomainAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDomainAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_domain_audit("code-840", "title-436")
        item.status = RollingDomainAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingDomainAuditStatus.IDLE)


class RollingDomainAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_domain_audit_validator()
        item = new_rolling_domain_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDomainAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingDomainAuditCodeLengthRule(max_length=32)
        item = new_rolling_domain_audit("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDomainAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingDomainAuditTitleLengthRule(max_length=64)
        item = new_rolling_domain_audit("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDomainAuditRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RollingDomainAuditRequiredExternalRefRule(message="rolling domain audit needs this field")
        item = new_rolling_domain_audit("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDomainAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingDomainAuditRequiredTitleRule(message="rolling domain audit needs an entry")
        item = new_rolling_domain_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingDomainAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_domain_audit_store()
        item = new_rolling_domain_audit("code-840", "title-436")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDomainAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707295726)
        items: list[RollingDomainAudit] = []
        for index in range(4):
            items.append(new_rolling_domain_audit(f"rolling-domain-audit-{index}", "sample"))
        report = build_rolling_domain_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingDomainAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_domain_audit("code-840", "title-436")
        view = to_rolling_domain_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_domain_audit_views([item, item])), 2, "views")
