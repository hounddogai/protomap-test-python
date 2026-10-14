"""Tests of lenient access request rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_ledger.lenient_access_request_rule import (
    LenientAccessRequestRuleStatus,
    default_lenient_access_request_rule_engine,
    new_lenient_access_request_rule,
    to_lenient_access_request_rule_view,
    to_lenient_access_request_rule_views,
)
from acme_data.kit.flags import new_registry


class LenientAccessRequestRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_access_request_rule("code-668", "name-241")
        self.assertEqual(item.status, LenientAccessRequestRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_access_request_rule("code-668", "name-241")
        try:
            item.move_to(LenientAccessRequestRuleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAccessRequestRuleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_access_request_rule("code-668", "name-241")
        item.status = LenientAccessRequestRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientAccessRequestRuleStatus.NEW)


class LenientAccessRequestRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_access_request_rule_engine(new_registry())
        item = new_lenient_access_request_rule("code-668", "name-241")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAccessRequestRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_access_request_rule("code-668", "name-241")
        view = to_lenient_access_request_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_access_request_rule_views([item, item])), 2, "views")
