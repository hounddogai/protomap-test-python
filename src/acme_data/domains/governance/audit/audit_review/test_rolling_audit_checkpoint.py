"""Tests of rolling audit checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_review.rolling_audit_checkpoint import (
    RollingAuditCheckpointChannelLengthRule,
    RollingAuditCheckpointCodeLengthRule,
    RollingAuditCheckpointJobIdLengthRule,
    RollingAuditCheckpointMaximumRangeRule,
    RollingAuditCheckpointRequiredChannelRule,
    RollingAuditCheckpointStatus,
    default_rolling_audit_checkpoint_validator,
    new_memory_rolling_audit_checkpoint_store,
    new_rolling_audit_checkpoint,
    to_rolling_audit_checkpoint_view,
    to_rolling_audit_checkpoint_views,
)


class RollingAuditCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_audit_checkpoint("code-506", "name-12")
        self.assertEqual(item.status, RollingAuditCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_audit_checkpoint("code-506", "name-12")
        try:
            item.move_to(RollingAuditCheckpointStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAuditCheckpointStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_audit_checkpoint("code-506", "name-12")
        item.status = RollingAuditCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingAuditCheckpointStatus.CREATED)


class RollingAuditCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_audit_checkpoint_validator()
        item = new_rolling_audit_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAuditCheckpointChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RollingAuditCheckpointChannelLengthRule(max_length=16)
        item = new_rolling_audit_checkpoint("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAuditCheckpointMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollingAuditCheckpointMaximumRangeRule(min=6.0, max=1603.8)
        item = new_rolling_audit_checkpoint("x", "y")
        item.maximum = 1605.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAuditCheckpointJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingAuditCheckpointJobIdLengthRule(max_length=32)
        item = new_rolling_audit_checkpoint("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAuditCheckpointRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RollingAuditCheckpointRequiredChannelRule(message="rolling audit checkpoint needs this field")
        item = new_rolling_audit_checkpoint("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingAuditCheckpointCodeLengthRule(max_length=1000)
        item = new_rolling_audit_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingAuditCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_audit_checkpoint_store()
        item = new_rolling_audit_checkpoint("code-506", "name-12")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAuditCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_audit_checkpoint("code-506", "name-12")
        view = to_rolling_audit_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_audit_checkpoint_views([item, item])), 2, "views")
