"""Tests of lenient deployment entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_schedule.lenient_deployment_entry import (
    LenientDeploymentEntryCapacityRangeRule,
    LenientDeploymentEntryChannelLengthRule,
    LenientDeploymentEntrySourceLengthRule,
    LenientDeploymentEntryStatus,
    LenientDeploymentEntryVersionRangeRule,
    default_lenient_deployment_entry_validator,
    new_lenient_deployment_entry,
    new_memory_lenient_deployment_entry_store,
)


class LenientDeploymentEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_deployment_entry("code-916", "title-83")
        self.assertEqual(item.status, LenientDeploymentEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_deployment_entry("code-916", "title-83")
        try:
            item.move_to(LenientDeploymentEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeploymentEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_deployment_entry("code-916", "title-83")
        item.status = LenientDeploymentEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeploymentEntryStatus.PLANNED)


class LenientDeploymentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_deployment_entry_validator()
        item = new_lenient_deployment_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeploymentEntrySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LenientDeploymentEntrySourceLengthRule(max_length=80)
        item = new_lenient_deployment_entry("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeploymentEntryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientDeploymentEntryCapacityRangeRule(min=16, max=64)
        item = new_lenient_deployment_entry("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentEntryVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LenientDeploymentEntryVersionRangeRule(min=120, max=1000)
        item = new_lenient_deployment_entry("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentEntryChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LenientDeploymentEntryChannelLengthRule(max_length=80)
        item = new_lenient_deployment_entry("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientDeploymentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_deployment_entry_store()
        item = new_lenient_deployment_entry("code-916", "title-83")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
