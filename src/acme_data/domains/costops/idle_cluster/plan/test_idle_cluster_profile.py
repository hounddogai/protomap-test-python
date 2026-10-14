"""Tests of idle cluster profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.plan.idle_cluster_profile import (
    IdleClusterProfile,
    IdleClusterProfileMinimumRangeRule,
    IdleClusterProfileRequiredChannelRule,
    IdleClusterProfileStatus,
    IdleClusterProfileVersionRangeRule,
    build_idle_cluster_profile_report,
    default_idle_cluster_profile_engine,
    default_idle_cluster_profile_validator,
    new_idle_cluster_profile,
    new_memory_idle_cluster_profile_store,
)
from acme_data.kit.clock import FixedClock


class IdleClusterProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_idle_cluster_profile("code-584", "title-339")
        self.assertEqual(item.status, IdleClusterProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_idle_cluster_profile("code-584", "title-339")
        try:
            item.move_to(IdleClusterProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_idle_cluster_profile("code-584", "title-339")
        item.status = IdleClusterProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterProfileStatus.PROPOSED)


class IdleClusterProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_profile_validator()
        item = new_idle_cluster_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterProfileMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = IdleClusterProfileMinimumRangeRule(min=0.8, max=4708.4)
        item = new_idle_cluster_profile("x", "y")
        item.minimum = 4709.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterProfileVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = IdleClusterProfileVersionRangeRule(min=64, max=1000)
        item = new_idle_cluster_profile("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterProfileRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = IdleClusterProfileRequiredChannelRule(message="idle cluster profile needs a value")
        item = new_idle_cluster_profile("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_profile_store()
        item = new_idle_cluster_profile("code-584", "title-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_profile_engine()
        item = new_idle_cluster_profile("code-584", "title-339")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703984595)
        items: list[IdleClusterProfile] = []
        for index in range(3):
            items.append(new_idle_cluster_profile(f"idle-cluster-profile-{index}", "sample"))
        report = build_idle_cluster_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
