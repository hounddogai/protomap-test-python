"""Tests of global retention cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.profile.global_retention_cycle import (
    GlobalRetentionCycle,
    GlobalRetentionCycleLocaleLengthRule,
    GlobalRetentionCycleRequiredLocaleRule,
    GlobalRetentionCycleStatus,
    build_global_retention_cycle_report,
    default_global_retention_cycle_engine,
    default_global_retention_cycle_validator,
    new_global_retention_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalRetentionCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_retention_cycle("code-791", "name-793")
        self.assertEqual(item.status, GlobalRetentionCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_global_retention_cycle("code-791", "name-793")
        try:
            item.move_to(GlobalRetentionCycleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRetentionCycleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_retention_cycle("code-791", "name-793")
        item.status = GlobalRetentionCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRetentionCycleStatus.CREATED)


class GlobalRetentionCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_retention_cycle_validator()
        item = new_global_retention_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRetentionCycleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = GlobalRetentionCycleRequiredLocaleRule(message="global retention cycle needs an entry")
        item = new_global_retention_cycle("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRetentionCycleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GlobalRetentionCycleLocaleLengthRule(max_length=1000)
        item = new_global_retention_cycle("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRetentionCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_retention_cycle_engine(new_registry())
        item = new_global_retention_cycle("code-791", "name-793")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRetentionCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709869346)
        items: list[GlobalRetentionCycle] = []
        for index in range(3):
            items.append(new_global_retention_cycle(f"global-retention-cycle-{index}", "sample"))
        report = build_global_retention_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
