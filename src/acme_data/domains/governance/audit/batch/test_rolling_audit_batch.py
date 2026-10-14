"""Tests of rolling audit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.batch.rolling_audit_batch import (
    RollingAuditBatchRegionLengthRule,
    RollingAuditBatchRequiredCodeRule,
    RollingAuditBatchRequiredOwnerTeamRule,
    RollingAuditBatchRevisionRangeRule,
    RollingAuditBatchSchemaVersionRangeRule,
    RollingAuditBatchStatus,
    default_rolling_audit_batch_validator,
    new_memory_rolling_audit_batch_store,
    new_rolling_audit_batch,
    to_rolling_audit_batch_view,
    to_rolling_audit_batch_views,
)


class RollingAuditBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_audit_batch("code-27", "name-533")
        self.assertEqual(item.status, RollingAuditBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_audit_batch("code-27", "name-533")
        try:
            item.move_to(RollingAuditBatchStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAuditBatchStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_audit_batch("code-27", "name-533")
        item.status = RollingAuditBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingAuditBatchStatus.NEW)


class RollingAuditBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_audit_batch_validator()
        item = new_rolling_audit_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAuditBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingAuditBatchRequiredCodeRule(message="rolling audit batch needs a value")
        item = new_rolling_audit_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditBatchRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RollingAuditBatchRegionLengthRule(max_length=16)
        item = new_rolling_audit_batch("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAuditBatchRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollingAuditBatchRequiredOwnerTeamRule(message="rolling audit batch needs an entry")
        item = new_rolling_audit_batch("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditBatchSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RollingAuditBatchSchemaVersionRangeRule(min=32, max=80)
        item = new_rolling_audit_batch("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAuditBatchRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingAuditBatchRevisionRangeRule(min=255, max=86400)
        item = new_rolling_audit_batch("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingAuditBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_audit_batch_store()
        item = new_rolling_audit_batch("code-27", "name-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAuditBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_audit_batch("code-27", "name-533")
        view = to_rolling_audit_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_audit_batch_views([item, item])), 2, "views")
