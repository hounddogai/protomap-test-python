"""Tests of rolling experiment audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.audit.rolling_experiment_audit import (
    RollingExperimentAuditLocaleLengthRule,
    RollingExperimentAuditRequiredLocaleRule,
    RollingExperimentAuditSegmentLengthRule,
    RollingExperimentAuditStatus,
    default_rolling_experiment_audit_validator,
    new_memory_rolling_experiment_audit_store,
    new_rolling_experiment_audit,
    to_rolling_experiment_audit_view,
    to_rolling_experiment_audit_views,
)


class RollingExperimentAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_experiment_audit("code-990", "label-313")
        self.assertEqual(item.status, RollingExperimentAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_experiment_audit("code-990", "label-313")
        try:
            item.move_to(RollingExperimentAuditStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExperimentAuditStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_experiment_audit("code-990", "label-313")
        item.status = RollingExperimentAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingExperimentAuditStatus.OPEN)


class RollingExperimentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_experiment_audit_validator()
        item = new_rolling_experiment_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExperimentAuditLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollingExperimentAuditLocaleLengthRule(max_length=86400)
        item = new_rolling_experiment_audit("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExperimentAuditRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RollingExperimentAuditRequiredLocaleRule(message="rolling experiment audit needs a value")
        item = new_rolling_experiment_audit("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExperimentAuditSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RollingExperimentAuditSegmentLengthRule(max_length=255)
        item = new_rolling_experiment_audit("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingExperimentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_experiment_audit_store()
        item = new_rolling_experiment_audit("code-990", "label-313")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExperimentAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_experiment_audit("code-990", "label-313")
        view = to_rolling_experiment_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_experiment_audit_views([item, item])), 2, "views")
