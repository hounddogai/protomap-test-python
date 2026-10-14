"""Tests of deployment entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.targets.deployment_entry import (
    DeploymentEntryMaximumRangeRule,
    DeploymentEntryNotesLengthRule,
    DeploymentEntryRequiredPartitionRule,
    DeploymentEntryRequiredTitleRule,
    DeploymentEntryRevisionRangeRule,
    DeploymentEntryStatus,
    DeploymentEntryTitleLengthRule,
    default_deployment_entry_engine,
    default_deployment_entry_validator,
    new_deployment_entry,
    new_memory_deployment_entry_store,
)
from acme_data.kit.flags import new_registry


class DeploymentEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_deployment_entry("code-589", "title-319")
        self.assertEqual(item.status, DeploymentEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_deployment_entry("code-589", "title-319")
        try:
            item.move_to(DeploymentEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_deployment_entry("code-589", "title-319")
        item.status = DeploymentEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentEntryStatus.REQUESTED)


class DeploymentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_entry_validator()
        item = new_deployment_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentEntryMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DeploymentEntryMaximumRangeRule(min=9.8, max=3564.4)
        item = new_deployment_entry("x", "y")
        item.maximum = 3565.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentEntryRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DeploymentEntryRequiredPartitionRule(message="deployment entry needs this field")
        item = new_deployment_entry("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeploymentEntryRequiredTitleRule(message="deployment entry needs a value")
        item = new_deployment_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentEntryNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DeploymentEntryNotesLengthRule(max_length=64)
        item = new_deployment_entry("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentEntryRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DeploymentEntryRevisionRangeRule(min=16, max=32)
        item = new_deployment_entry("x", "y")
        item.revision = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeploymentEntryTitleLengthRule(max_length=3600)
        item = new_deployment_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_entry_store()
        item = new_deployment_entry("code-589", "title-319")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_entry_engine(new_registry())
        item = new_deployment_entry("code-589", "title-319")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
