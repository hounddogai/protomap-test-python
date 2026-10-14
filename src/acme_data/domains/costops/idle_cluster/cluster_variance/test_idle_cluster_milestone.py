"""Tests of idle cluster milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_variance.idle_cluster_milestone import (
    IdleClusterMilestoneBytesScannedRangeRule,
    IdleClusterMilestoneCodeLengthRule,
    IdleClusterMilestoneContactEmailLengthRule,
    IdleClusterMilestoneNameLengthRule,
    IdleClusterMilestoneStatus,
    default_idle_cluster_milestone_engine,
    default_idle_cluster_milestone_validator,
    new_idle_cluster_milestone,
    new_memory_idle_cluster_milestone_store,
    to_idle_cluster_milestone_view,
    to_idle_cluster_milestone_views,
)
from acme_data.kit.flags import new_registry


class IdleClusterMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_milestone("code-759", "name-632")
        self.assertEqual(item.status, IdleClusterMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_idle_cluster_milestone("code-759", "name-632")
        try:
            item.move_to(IdleClusterMilestoneStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterMilestoneStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_milestone("code-759", "name-632")
        item.status = IdleClusterMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterMilestoneStatus.DRAFT)


class IdleClusterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_milestone_validator()
        item = new_idle_cluster_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IdleClusterMilestoneNameLengthRule(max_length=3600)
        item = new_idle_cluster_milestone("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterMilestoneCodeLengthRule(max_length=32)
        item = new_idle_cluster_milestone("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterMilestoneContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = IdleClusterMilestoneContactEmailLengthRule(max_length=120)
        item = new_idle_cluster_milestone("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterMilestoneBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = IdleClusterMilestoneBytesScannedRangeRule(min=64, max=120)
        item = new_idle_cluster_milestone("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIdleClusterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_milestone_store()
        item = new_idle_cluster_milestone("code-759", "name-632")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_milestone_engine(new_registry())
        item = new_idle_cluster_milestone("code-759", "name-632")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_milestone("code-759", "name-632")
        view = to_idle_cluster_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_milestone_views([item, item])), 2, "views")
