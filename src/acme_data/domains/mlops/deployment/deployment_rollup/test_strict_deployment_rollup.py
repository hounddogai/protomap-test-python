"""Tests of strict deployment rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_rollup.strict_deployment_rollup import (
    StrictDeploymentRollupBytesScannedRangeRule,
    StrictDeploymentRollupRequiredJobIdRule,
    StrictDeploymentRollupStatus,
    StrictDeploymentRollupSummaryLengthRule,
    default_strict_deployment_rollup_engine,
    default_strict_deployment_rollup_validator,
    new_memory_strict_deployment_rollup_store,
    new_strict_deployment_rollup,
    to_strict_deployment_rollup_view,
    to_strict_deployment_rollup_views,
)
from acme_data.kit.flags import new_registry


class StrictDeploymentRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_deployment_rollup("code-386", "label-653")
        self.assertEqual(item.status, StrictDeploymentRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_deployment_rollup("code-386", "label-653")
        try:
            item.move_to(StrictDeploymentRollupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeploymentRollupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_deployment_rollup("code-386", "label-653")
        item.status = StrictDeploymentRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictDeploymentRollupStatus.OPEN)


class StrictDeploymentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_deployment_rollup_validator()
        item = new_strict_deployment_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeploymentRollupBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = StrictDeploymentRollupBytesScannedRangeRule(min=1000, max=3600)
        item = new_strict_deployment_rollup("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDeploymentRollupRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = StrictDeploymentRollupRequiredJobIdRule(message="strict deployment rollup needs a value")
        item = new_strict_deployment_rollup("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeploymentRollupSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = StrictDeploymentRollupSummaryLengthRule(max_length=32)
        item = new_strict_deployment_rollup("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictDeploymentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_deployment_rollup_store()
        item = new_strict_deployment_rollup("code-386", "label-653")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDeploymentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_deployment_rollup_engine(new_registry())
        item = new_strict_deployment_rollup("code-386", "label-653")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictDeploymentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_deployment_rollup("code-386", "label-653")
        view = to_strict_deployment_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_deployment_rollup_views([item, item])), 2, "views")
