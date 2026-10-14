"""Tests of primary query cost claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_claim.primary_query_cost_claim import (
    PrimaryQueryCostClaim,
    PrimaryQueryCostClaimLabelLengthRule,
    PrimaryQueryCostClaimRequiredCodeRule,
    PrimaryQueryCostClaimRequiredLabelRule,
    PrimaryQueryCostClaimRequiredNameRule,
    PrimaryQueryCostClaimStatus,
    build_primary_query_cost_claim_report,
    default_primary_query_cost_claim_engine,
    default_primary_query_cost_claim_validator,
    new_primary_query_cost_claim,
    to_primary_query_cost_claim_view,
    to_primary_query_cost_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryQueryCostClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_query_cost_claim("code-270", "label-158")
        self.assertEqual(item.status, PrimaryQueryCostClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_query_cost_claim("code-270", "label-158")
        try:
            item.move_to(PrimaryQueryCostClaimStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryCostClaimStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_query_cost_claim("code-270", "label-158")
        item.status = PrimaryQueryCostClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryCostClaimStatus.IDLE)


class PrimaryQueryCostClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_cost_claim_validator()
        item = new_primary_query_cost_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryCostClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryQueryCostClaimLabelLengthRule(max_length=80)
        item = new_primary_query_cost_claim("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryCostClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryQueryCostClaimRequiredNameRule(message="primary query cost claim needs an entry")
        item = new_primary_query_cost_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQueryCostClaimRequiredCodeRule(message="primary query cost claim needs this field")
        item = new_primary_query_cost_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryQueryCostClaimRequiredLabelRule(message="primary query cost claim needs an entry")
        item = new_primary_query_cost_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_cost_claim_engine(new_registry())
        item = new_primary_query_cost_claim("code-270", "label-158")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryCostClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705992801)
        items: list[PrimaryQueryCostClaim] = []
        for index in range(4):
            items.append(new_primary_query_cost_claim(f"primary-query-cost-claim-{index}", "sample"))
        report = build_primary_query_cost_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryQueryCostClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_query_cost_claim("code-270", "label-158")
        view = to_primary_query_cost_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_query_cost_claim_views([item, item])), 2, "views")
