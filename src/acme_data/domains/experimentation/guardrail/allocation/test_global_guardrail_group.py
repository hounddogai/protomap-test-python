"""Tests of global guardrail group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.allocation.global_guardrail_group import (
    GlobalGuardrailGroupStatus,
    default_global_guardrail_group_engine,
    new_global_guardrail_group,
    to_global_guardrail_group_view,
    to_global_guardrail_group_views,
)
from acme_data.kit.flags import new_registry


class GlobalGuardrailGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_guardrail_group("code-603", "name-22")
        self.assertEqual(item.status, GlobalGuardrailGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_guardrail_group("code-603", "name-22")
        try:
            item.move_to(GlobalGuardrailGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGuardrailGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_guardrail_group("code-603", "name-22")
        item.status = GlobalGuardrailGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGuardrailGroupStatus.NEW)


class GlobalGuardrailGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_guardrail_group_engine(new_registry())
        item = new_global_guardrail_group("code-603", "name-22")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGuardrailGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_guardrail_group("code-603", "name-22")
        view = to_global_guardrail_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_guardrail_group_views([item, item])), 2, "views")
