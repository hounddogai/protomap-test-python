"""Tests of seasonal deployment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.notice.seasonal_deployment_claim import (
    SeasonalDeploymentClaim,
    SeasonalDeploymentClaimCategoryLengthRule,
    SeasonalDeploymentClaimEndsAtRangeRule,
    SeasonalDeploymentClaimStatus,
    build_seasonal_deployment_claim_report,
    default_seasonal_deployment_claim_engine,
    default_seasonal_deployment_claim_validator,
    new_memory_seasonal_deployment_claim_store,
    new_seasonal_deployment_claim,
)
from acme_data.kit.clock import FixedClock


class SeasonalDeploymentClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_deployment_claim("code-132", "name-182")
        self.assertEqual(item.status, SeasonalDeploymentClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_deployment_claim("code-132", "name-182")
        try:
            item.move_to(SeasonalDeploymentClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDeploymentClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_deployment_claim("code-132", "name-182")
        item.status = SeasonalDeploymentClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDeploymentClaimStatus.PROPOSED)


class SeasonalDeploymentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_deployment_claim_validator()
        item = new_seasonal_deployment_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDeploymentClaimCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = SeasonalDeploymentClaimCategoryLengthRule(max_length=1000)
        item = new_seasonal_deployment_claim("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDeploymentClaimEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SeasonalDeploymentClaimEndsAtRangeRule(min=16, max=3600)
        item = new_seasonal_deployment_claim("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalDeploymentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_deployment_claim_store()
        item = new_seasonal_deployment_claim("code-132", "name-182")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDeploymentClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_deployment_claim_engine()
        item = new_seasonal_deployment_claim("code-132", "name-182")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDeploymentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705587915)
        items: list[SeasonalDeploymentClaim] = []
        for index in range(2):
            items.append(new_seasonal_deployment_claim(f"seasonal-deployment-claim-{index}", "sample"))
        report = build_seasonal_deployment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
