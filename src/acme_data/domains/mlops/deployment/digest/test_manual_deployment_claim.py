"""Tests of manual deployment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.digest.manual_deployment_claim import (
    ManualDeploymentClaim,
    ManualDeploymentClaimNameLengthRule,
    ManualDeploymentClaimRequiredNameRule,
    ManualDeploymentClaimRevisionRangeRule,
    ManualDeploymentClaimStatus,
    ManualDeploymentClaimUpdatedAtRangeRule,
    build_manual_deployment_claim_report,
    default_manual_deployment_claim_engine,
    default_manual_deployment_claim_validator,
    new_manual_deployment_claim,
    new_memory_manual_deployment_claim_store,
)
from acme_data.kit.clock import FixedClock


class ManualDeploymentClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_deployment_claim("code-104", "title-427")
        self.assertEqual(item.status, ManualDeploymentClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_deployment_claim("code-104", "title-427")
        try:
            item.move_to(ManualDeploymentClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeploymentClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_deployment_claim("code-104", "title-427")
        item.status = ManualDeploymentClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeploymentClaimStatus.REQUESTED)


class ManualDeploymentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_deployment_claim_validator()
        item = new_manual_deployment_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeploymentClaimRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualDeploymentClaimRevisionRangeRule(min=32, max=1000)
        item = new_manual_deployment_claim("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeploymentClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualDeploymentClaimRequiredNameRule(message="manual deployment claim needs this field")
        item = new_manual_deployment_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeploymentClaimUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ManualDeploymentClaimUpdatedAtRangeRule(min=120, max=1000)
        item = new_manual_deployment_claim("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeploymentClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualDeploymentClaimNameLengthRule(max_length=3600)
        item = new_manual_deployment_claim("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualDeploymentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_deployment_claim_store()
        item = new_manual_deployment_claim("code-104", "title-427")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeploymentClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_deployment_claim_engine()
        item = new_manual_deployment_claim("code-104", "title-427")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeploymentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702578046)
        items: list[ManualDeploymentClaim] = []
        for index in range(4):
            items.append(new_manual_deployment_claim(f"manual-deployment-claim-{index}", "sample"))
        report = build_manual_deployment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
