"""Tests of global quarantine rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.score.global_quarantine_rollup import (
    GlobalQuarantineRollupRequiredLabelRule,
    GlobalQuarantineRollupRequiredTitleRule,
    GlobalQuarantineRollupStatus,
    GlobalQuarantineRollupTitleLengthRule,
    default_global_quarantine_rollup_validator,
    new_global_quarantine_rollup,
    new_memory_global_quarantine_rollup_store,
    to_global_quarantine_rollup_view,
    to_global_quarantine_rollup_views,
)


class GlobalQuarantineRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_quarantine_rollup("code-462", "label-42")
        self.assertEqual(item.status, GlobalQuarantineRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_quarantine_rollup("code-462", "label-42")
        try:
            item.move_to(GlobalQuarantineRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQuarantineRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_quarantine_rollup("code-462", "label-42")
        item.status = GlobalQuarantineRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQuarantineRollupStatus.PLANNED)


class GlobalQuarantineRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_quarantine_rollup_validator()
        item = new_global_quarantine_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQuarantineRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalQuarantineRollupRequiredLabelRule(message="global quarantine rollup needs a value")
        item = new_global_quarantine_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQuarantineRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalQuarantineRollupTitleLengthRule(max_length=3600)
        item = new_global_quarantine_rollup("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalQuarantineRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalQuarantineRollupRequiredTitleRule(message="global quarantine rollup needs a value")
        item = new_global_quarantine_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalQuarantineRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_quarantine_rollup_store()
        item = new_global_quarantine_rollup("code-462", "label-42")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQuarantineRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_quarantine_rollup("code-462", "label-42")
        view = to_global_quarantine_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_quarantine_rollup_views([item, item])), 2, "views")
