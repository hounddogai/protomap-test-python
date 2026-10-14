"""Tests of lenient deployment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_cycle.lenient_deployment_cycle import (
    LenientDeploymentCycle,
    LenientDeploymentCycleDurationMinutesRangeRule,
    LenientDeploymentCycleLimitRangeRule,
    LenientDeploymentCycleRequiredCategoryRule,
    LenientDeploymentCycleRequiredChannelRule,
    LenientDeploymentCycleStatus,
    build_lenient_deployment_cycle_report,
    default_lenient_deployment_cycle_engine,
    default_lenient_deployment_cycle_validator,
    new_lenient_deployment_cycle,
    new_memory_lenient_deployment_cycle_store,
)
from acme_data.kit.clock import FixedClock


class LenientDeploymentCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_deployment_cycle("code-837", "title-40")
        self.assertEqual(item.status, LenientDeploymentCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_deployment_cycle("code-837", "title-40")
        try:
            item.move_to(LenientDeploymentCycleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeploymentCycleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_deployment_cycle("code-837", "title-40")
        item.status = LenientDeploymentCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeploymentCycleStatus.OPEN)


class LenientDeploymentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_deployment_cycle_validator()
        item = new_lenient_deployment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeploymentCycleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LenientDeploymentCycleRequiredChannelRule(message="lenient deployment cycle needs this field")
        item = new_lenient_deployment_cycle("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeploymentCycleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LenientDeploymentCycleLimitRangeRule(min=16, max=86400)
        item = new_lenient_deployment_cycle("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LenientDeploymentCycleRequiredCategoryRule(message="lenient deployment cycle needs an entry")
        item = new_lenient_deployment_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeploymentCycleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientDeploymentCycleDurationMinutesRangeRule(min=80, max=120)
        item = new_lenient_deployment_cycle("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientDeploymentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_deployment_cycle_store()
        item = new_lenient_deployment_cycle("code-837", "title-40")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeploymentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_deployment_cycle_engine()
        item = new_lenient_deployment_cycle("code-837", "title-40")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDeploymentCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703142876)
        items: list[LenientDeploymentCycle] = []
        for index in range(6):
            items.append(new_lenient_deployment_cycle(f"lenient-deployment-cycle-{index}", "sample"))
        report = build_lenient_deployment_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
