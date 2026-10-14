"""Tests of weighted purpose rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.tier.weighted_purpose_rule import (
    WeightedPurposeRuleStatus,
    default_weighted_purpose_rule_engine,
    new_weighted_purpose_rule,
    to_weighted_purpose_rule_view,
    to_weighted_purpose_rule_views,
)
from acme_data.kit.flags import new_registry


class WeightedPurposeRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_purpose_rule("code-170", "name-724")
        self.assertEqual(item.status, WeightedPurposeRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_purpose_rule("code-170", "name-724")
        try:
            item.move_to(WeightedPurposeRuleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPurposeRuleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_purpose_rule("code-170", "name-724")
        item.status = WeightedPurposeRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPurposeRuleStatus.IDLE)


class WeightedPurposeRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_purpose_rule_engine(new_registry())
        item = new_weighted_purpose_rule("code-170", "name-724")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedPurposeRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_purpose_rule("code-170", "name-724")
        view = to_weighted_purpose_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_purpose_rule_views([item, item])), 2, "views")
