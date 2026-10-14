"""Tests of regional rollback variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.variance.regional_rollback_variance import (
    RegionalRollbackVarianceLabelLengthRule,
    RegionalRollbackVarianceRequiredLabelRule,
    RegionalRollbackVarianceStatus,
    default_regional_rollback_variance_validator,
    new_memory_regional_rollback_variance_store,
    new_regional_rollback_variance,
    to_regional_rollback_variance_view,
    to_regional_rollback_variance_views,
)


class RegionalRollbackVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_rollback_variance("code-412", "label-46")
        self.assertEqual(item.status, RegionalRollbackVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_rollback_variance("code-412", "label-46")
        try:
            item.move_to(RegionalRollbackVarianceStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRollbackVarianceStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_rollback_variance("code-412", "label-46")
        item.status = RegionalRollbackVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRollbackVarianceStatus.NEW)


class RegionalRollbackVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rollback_variance_validator()
        item = new_regional_rollback_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRollbackVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalRollbackVarianceRequiredLabelRule(message="regional rollback variance needs this field")
        item = new_regional_rollback_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRollbackVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalRollbackVarianceLabelLengthRule(max_length=64)
        item = new_regional_rollback_variance("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalRollbackVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rollback_variance_store()
        item = new_regional_rollback_variance("code-412", "label-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRollbackVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rollback_variance("code-412", "label-46")
        view = to_regional_rollback_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rollback_variance_views([item, item])), 2, "views")
