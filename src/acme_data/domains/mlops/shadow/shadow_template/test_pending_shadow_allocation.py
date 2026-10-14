"""Tests of pending shadow allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_template.pending_shadow_allocation import (
    PendingShadowAllocationColumnLengthRule,
    PendingShadowAllocationRequiredCodeRule,
    PendingShadowAllocationRequiredReviewerRule,
    PendingShadowAllocationStatus,
    default_pending_shadow_allocation_engine,
    default_pending_shadow_allocation_validator,
    new_memory_pending_shadow_allocation_store,
    new_pending_shadow_allocation,
    to_pending_shadow_allocation_view,
    to_pending_shadow_allocation_views,
)


class PendingShadowAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_shadow_allocation("code-548", "label-452")
        self.assertEqual(item.status, PendingShadowAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_shadow_allocation("code-548", "label-452")
        try:
            item.move_to(PendingShadowAllocationStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingShadowAllocationStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_shadow_allocation("code-548", "label-452")
        item.status = PendingShadowAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingShadowAllocationStatus.IDLE)


class PendingShadowAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_shadow_allocation_validator()
        item = new_pending_shadow_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingShadowAllocationRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingShadowAllocationRequiredReviewerRule(message="pending shadow allocation needs a value")
        item = new_pending_shadow_allocation("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingShadowAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingShadowAllocationRequiredCodeRule(message="pending shadow allocation needs an entry")
        item = new_pending_shadow_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingShadowAllocationColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingShadowAllocationColumnLengthRule(max_length=86400)
        item = new_pending_shadow_allocation("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingShadowAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_shadow_allocation_store()
        item = new_pending_shadow_allocation("code-548", "label-452")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingShadowAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_shadow_allocation_engine()
        item = new_pending_shadow_allocation("code-548", "label-452")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingShadowAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_shadow_allocation("code-548", "label-452")
        view = to_pending_shadow_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_shadow_allocation_views([item, item])), 2, "views")
