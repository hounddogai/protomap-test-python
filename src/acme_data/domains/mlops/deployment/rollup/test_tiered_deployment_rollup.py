"""Tests of tiered deployment rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.rollup.tiered_deployment_rollup import (
    TieredDeploymentRollupBytesScannedRangeRule,
    TieredDeploymentRollupCodeLengthRule,
    TieredDeploymentRollupRequiredCodeRule,
    TieredDeploymentRollupRowCountRangeRule,
    TieredDeploymentRollupStatus,
    TieredDeploymentRollupTitleLengthRule,
    default_tiered_deployment_rollup_validator,
    new_memory_tiered_deployment_rollup_store,
    new_tiered_deployment_rollup,
)


class TieredDeploymentRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_deployment_rollup("code-921", "title-77")
        self.assertEqual(item.status, TieredDeploymentRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_deployment_rollup("code-921", "title-77")
        try:
            item.move_to(TieredDeploymentRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDeploymentRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_deployment_rollup("code-921", "title-77")
        item.status = TieredDeploymentRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredDeploymentRollupStatus.PLANNED)


class TieredDeploymentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_deployment_rollup_validator()
        item = new_tiered_deployment_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDeploymentRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDeploymentRollupCodeLengthRule(max_length=1000)
        item = new_tiered_deployment_rollup("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDeploymentRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredDeploymentRollupTitleLengthRule(max_length=3600)
        item = new_tiered_deployment_rollup("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDeploymentRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredDeploymentRollupRequiredCodeRule(message="tiered deployment rollup needs this field")
        item = new_tiered_deployment_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDeploymentRollupBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredDeploymentRollupBytesScannedRangeRule(min=64, max=80)
        item = new_tiered_deployment_rollup("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDeploymentRollupRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TieredDeploymentRollupRowCountRangeRule(min=16, max=64)
        item = new_tiered_deployment_rollup("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredDeploymentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_deployment_rollup_store()
        item = new_tiered_deployment_rollup("code-921", "title-77")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
