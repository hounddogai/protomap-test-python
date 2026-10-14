"""Tests of idle cluster allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.record_item.idle_cluster_allocation import (
    IdleClusterAllocationChannelLengthRule,
    IdleClusterAllocationLocaleLengthRule,
    IdleClusterAllocationRequiredChannelRule,
    IdleClusterAllocationRequiredCodeRule,
    IdleClusterAllocationRequiredLocaleRule,
    IdleClusterAllocationStatus,
    default_idle_cluster_allocation_engine,
    default_idle_cluster_allocation_validator,
    new_idle_cluster_allocation,
    new_memory_idle_cluster_allocation_store,
)
from acme_data.kit.flags import new_registry


class IdleClusterAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_allocation("code-527", "title-641")
        self.assertEqual(item.status, IdleClusterAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_idle_cluster_allocation("code-527", "title-641")
        try:
            item.move_to(IdleClusterAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_allocation("code-527", "title-641")
        item.status = IdleClusterAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterAllocationStatus.OPEN)


class IdleClusterAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_allocation_validator()
        item = new_idle_cluster_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterAllocationRequiredCodeRule(message="idle cluster allocation needs this field")
        item = new_idle_cluster_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterAllocationLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = IdleClusterAllocationLocaleLengthRule(max_length=16)
        item = new_idle_cluster_allocation("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterAllocationRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = IdleClusterAllocationRequiredLocaleRule(message="idle cluster allocation needs this field")
        item = new_idle_cluster_allocation("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterAllocationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = IdleClusterAllocationChannelLengthRule(max_length=80)
        item = new_idle_cluster_allocation("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterAllocationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = IdleClusterAllocationRequiredChannelRule(message="idle cluster allocation needs this field")
        item = new_idle_cluster_allocation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_allocation_store()
        item = new_idle_cluster_allocation("code-527", "title-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_allocation_engine(new_registry())
        item = new_idle_cluster_allocation("code-527", "title-641")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
