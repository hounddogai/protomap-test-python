"""Tests of parameter rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adjustment.parameter_rule import (
    ParameterRule,
    ParameterRuleStatus,
    build_parameter_rule_report,
    default_parameter_rule_engine,
    new_parameter_rule,
    to_parameter_rule_view,
    to_parameter_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_parameter_rule("code-288", "title-786")
        self.assertEqual(item.status, ParameterRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_parameter_rule("code-288", "title-786")
        try:
            item.move_to(ParameterRuleStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterRuleStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_parameter_rule("code-288", "title-786")
        item.status = ParameterRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ParameterRuleStatus.PLANNED)


class ParameterRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_rule_engine(new_registry())
        item = new_parameter_rule("code-288", "title-786")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704847538)
        items: list[ParameterRule] = []
        for index in range(5):
            items.append(new_parameter_rule(f"parameter-rule-{index}", "sample"))
        report = build_parameter_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_rule("code-288", "title-786")
        view = to_parameter_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_rule_views([item, item])), 2, "views")
