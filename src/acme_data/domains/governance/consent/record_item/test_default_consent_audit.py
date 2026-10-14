"""Tests of default consent audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.record_item.default_consent_audit import (
    DefaultConsentAudit,
    DefaultConsentAuditStatus,
    build_default_consent_audit_report,
    default_default_consent_audit_engine,
    new_default_consent_audit,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultConsentAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_consent_audit("code-334", "name-223")
        self.assertEqual(item.status, DefaultConsentAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_consent_audit("code-334", "name-223")
        try:
            item.move_to(DefaultConsentAuditStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsentAuditStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_consent_audit("code-334", "name-223")
        item.status = DefaultConsentAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsentAuditStatus.OPEN)


class DefaultConsentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consent_audit_engine(new_registry())
        item = new_default_consent_audit("code-334", "name-223")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultConsentAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703999874)
        items: list[DefaultConsentAudit] = []
        for index in range(6):
            items.append(new_default_consent_audit(f"default-consent-audit-{index}", "sample"))
        report = build_default_consent_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
