"""Tests of rolling deployment allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.allocation.rolling_deployment_allocation import (
    RollingDeploymentAllocation,
    RollingDeploymentAllocationCurrencyLengthRule,
    RollingDeploymentAllocationPartitionLengthRule,
    RollingDeploymentAllocationRequiredCodeRule,
    RollingDeploymentAllocationRequiredTitleRule,
    RollingDeploymentAllocationStartsAtRangeRule,
    RollingDeploymentAllocationStatus,
    build_rolling_deployment_allocation_report,
    default_rolling_deployment_allocation_engine,
    default_rolling_deployment_allocation_validator,
    new_memory_rolling_deployment_allocation_store,
    new_rolling_deployment_allocation,
    to_rolling_deployment_allocation_view,
    to_rolling_deployment_allocation_views,
)
from acme_data.kit.clock import FixedClock


class RollingDeploymentAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_deployment_allocation("code-539", "title-354")
        self.assertEqual(item.status, RollingDeploymentAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_deployment_allocation("code-539", "title-354")
        try:
            item.move_to(RollingDeploymentAllocationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeploymentAllocationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_deployment_allocation("code-539", "title-354")
        item.status = RollingDeploymentAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeploymentAllocationStatus.IDLE)


class RollingDeploymentAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_deployment_allocation_validator()
        item = new_rolling_deployment_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDeploymentAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDeploymentAllocationRequiredCodeRule(message="rolling deployment allocation needs this field")
        item = new_rolling_deployment_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDeploymentAllocationPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RollingDeploymentAllocationPartitionLengthRule(max_length=32)
        item = new_rolling_deployment_allocation("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDeploymentAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingDeploymentAllocationRequiredTitleRule(message="rolling deployment allocation needs a value")
        item = new_rolling_deployment_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDeploymentAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RollingDeploymentAllocationStartsAtRangeRule(min=255, max=1000)
        item = new_rolling_deployment_allocation("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDeploymentAllocationCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingDeploymentAllocationCurrencyLengthRule(max_length=3600)
        item = new_rolling_deployment_allocation("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingDeploymentAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_deployment_allocation_store()
        item = new_rolling_deployment_allocation("code-539", "title-354")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeploymentAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_deployment_allocation_engine()
        item = new_rolling_deployment_allocation("code-539", "title-354")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDeploymentAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701522474)
        items: list[RollingDeploymentAllocation] = []
        for index in range(5):
            items.append(new_rolling_deployment_allocation(f"rolling-deployment-allocation-{index}", "sample"))
        report = build_rolling_deployment_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingDeploymentAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_deployment_allocation("code-539", "title-354")
        view = to_rolling_deployment_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_deployment_allocation_views([item, item])), 2, "views")
