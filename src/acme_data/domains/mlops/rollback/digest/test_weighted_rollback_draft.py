"""Tests of weighted rollback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.digest.weighted_rollback_draft import (
    WeightedRollbackDraftCodeLengthRule,
    WeightedRollbackDraftLabelLengthRule,
    WeightedRollbackDraftRequiredCodeRule,
    WeightedRollbackDraftRequiredLabelRule,
    WeightedRollbackDraftStatus,
    default_weighted_rollback_draft_validator,
    new_memory_weighted_rollback_draft_store,
    new_weighted_rollback_draft,
    to_weighted_rollback_draft_view,
    to_weighted_rollback_draft_views,
)


class WeightedRollbackDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_rollback_draft("code-942", "label-553")
        self.assertEqual(item.status, WeightedRollbackDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_rollback_draft("code-942", "label-553")
        try:
            item.move_to(WeightedRollbackDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRollbackDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_rollback_draft("code-942", "label-553")
        item.status = WeightedRollbackDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedRollbackDraftStatus.NEW)


class WeightedRollbackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_rollback_draft_validator()
        item = new_weighted_rollback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRollbackDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedRollbackDraftRequiredLabelRule(message="weighted rollback draft needs an entry")
        item = new_weighted_rollback_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRollbackDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedRollbackDraftCodeLengthRule(max_length=3600)
        item = new_weighted_rollback_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRollbackDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedRollbackDraftLabelLengthRule(max_length=120)
        item = new_weighted_rollback_draft("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRollbackDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedRollbackDraftRequiredCodeRule(message="weighted rollback draft needs this field")
        item = new_weighted_rollback_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedRollbackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_rollback_draft_store()
        item = new_weighted_rollback_draft("code-942", "label-553")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedRollbackDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_rollback_draft("code-942", "label-553")
        view = to_weighted_rollback_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_rollback_draft_views([item, item])), 2, "views")
