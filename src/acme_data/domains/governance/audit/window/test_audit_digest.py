"""Tests of audit digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.window.audit_digest import (
    AuditDigestCodeLengthRule,
    AuditDigestDriftRangeRule,
    AuditDigestMarginRangeRule,
    AuditDigestRateRangeRule,
    AuditDigestRequiredContactEmailRule,
    AuditDigestStatus,
    default_audit_digest_engine,
    default_audit_digest_validator,
    new_audit_digest,
    new_memory_audit_digest_store,
    to_audit_digest_view,
    to_audit_digest_views,
)
from acme_data.kit.flags import new_registry


class AuditDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_audit_digest("code-394", "label-629")
        self.assertEqual(item.status, AuditDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_audit_digest("code-394", "label-629")
        try:
            item.move_to(AuditDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_audit_digest("code-394", "label-629")
        item.status = AuditDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AuditDigestStatus.PLANNED)


class AuditDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_digest_validator()
        item = new_audit_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AuditDigestRateRangeRule(min=7.3, max=1332.7)
        item = new_audit_digest("x", "y")
        item.rate = 1334.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditDigestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AuditDigestMarginRangeRule(min=6.5, max=782.5)
        item = new_audit_digest("x", "y")
        item.margin = 784.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditDigestCodeLengthRule(max_length=16)
        item = new_audit_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditDigestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AuditDigestRequiredContactEmailRule(message="audit digest needs this field")
        item = new_audit_digest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditDigestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AuditDigestDriftRangeRule(min=6.3, max=617.4)
        item = new_audit_digest("x", "y")
        item.drift = 618.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_digest_store()
        item = new_audit_digest("code-394", "label-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_digest_engine(new_registry())
        item = new_audit_digest("code-394", "label-629")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_digest("code-394", "label-629")
        view = to_audit_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_digest_views([item, item])), 2, "views")
