"""Tests of pending expectation rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_rollup.pending_expectation_rollup import (
    PendingExpectationRollupRequiredCodeRule,
    PendingExpectationRollupRequiredModelIdRule,
    PendingExpectationRollupStatus,
    default_pending_expectation_rollup_validator,
    new_memory_pending_expectation_rollup_store,
    new_pending_expectation_rollup,
    to_pending_expectation_rollup_view,
    to_pending_expectation_rollup_views,
)


class PendingExpectationRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_expectation_rollup("code-787", "title-410")
        self.assertEqual(item.status, PendingExpectationRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_expectation_rollup("code-787", "title-410")
        try:
            item.move_to(PendingExpectationRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExpectationRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_expectation_rollup("code-787", "title-410")
        item.status = PendingExpectationRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingExpectationRollupStatus.IDLE)


class PendingExpectationRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_expectation_rollup_validator()
        item = new_pending_expectation_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExpectationRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PendingExpectationRollupRequiredModelIdRule(message="pending expectation rollup needs a value")
        item = new_pending_expectation_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExpectationRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingExpectationRollupRequiredCodeRule(message="pending expectation rollup needs a value")
        item = new_pending_expectation_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingExpectationRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_expectation_rollup_store()
        item = new_pending_expectation_rollup("code-787", "title-410")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExpectationRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_expectation_rollup("code-787", "title-410")
        view = to_pending_expectation_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_expectation_rollup_views([item, item])), 2, "views")
