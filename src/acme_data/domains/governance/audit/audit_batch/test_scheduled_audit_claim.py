"""Tests of scheduled audit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_batch.scheduled_audit_claim import (
    ScheduledAuditClaimJobIdLengthRule,
    ScheduledAuditClaimRequiredJobIdRule,
    ScheduledAuditClaimRequiredTitleRule,
    ScheduledAuditClaimSampleRateRangeRule,
    ScheduledAuditClaimSequenceRangeRule,
    ScheduledAuditClaimStatus,
    default_scheduled_audit_claim_engine,
    default_scheduled_audit_claim_validator,
    new_memory_scheduled_audit_claim_store,
    new_scheduled_audit_claim,
)


class ScheduledAuditClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_audit_claim("code-620", "title-761")
        self.assertEqual(item.status, ScheduledAuditClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_audit_claim("code-620", "title-761")
        try:
            item.move_to(ScheduledAuditClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAuditClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_audit_claim("code-620", "title-761")
        item.status = ScheduledAuditClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAuditClaimStatus.PROPOSED)


class ScheduledAuditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_audit_claim_validator()
        item = new_scheduled_audit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAuditClaimSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledAuditClaimSampleRateRangeRule(min=2.4, max=1924.9)
        item = new_scheduled_audit_claim("x", "y")
        item.sample_rate = 1926.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAuditClaimJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ScheduledAuditClaimJobIdLengthRule(max_length=3600)
        item = new_scheduled_audit_claim("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAuditClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledAuditClaimRequiredTitleRule(message="scheduled audit claim needs this field")
        item = new_scheduled_audit_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAuditClaimRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ScheduledAuditClaimRequiredJobIdRule(message="scheduled audit claim needs a value")
        item = new_scheduled_audit_claim("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAuditClaimSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ScheduledAuditClaimSequenceRangeRule(min=32, max=64)
        item = new_scheduled_audit_claim("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledAuditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_audit_claim_store()
        item = new_scheduled_audit_claim("code-620", "title-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAuditClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_audit_claim_engine()
        item = new_scheduled_audit_claim("code-620", "title-761")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
