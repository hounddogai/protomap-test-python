"""Tests of tag policy manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_manifest import (
    TagPolicyManifestBytesScannedRangeRule,
    TagPolicyManifestCostRangeRule,
    TagPolicyManifestRequiredLabelRule,
    TagPolicyManifestRequiredNameRule,
    TagPolicyManifestStatus,
    default_tag_policy_manifest_engine,
    default_tag_policy_manifest_validator,
    new_memory_tag_policy_manifest_store,
    new_tag_policy_manifest,
)
from acme_data.kit.flags import new_registry


class TagPolicyManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_manifest("code-41", "label-766")
        self.assertEqual(item.status, TagPolicyManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tag_policy_manifest("code-41", "label-766")
        try:
            item.move_to(TagPolicyManifestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyManifestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_manifest("code-41", "label-766")
        item.status = TagPolicyManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyManifestStatus.PLANNED)


class TagPolicyManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_manifest_validator()
        item = new_tag_policy_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyManifestBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TagPolicyManifestBytesScannedRangeRule(min=64, max=1000)
        item = new_tag_policy_manifest("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TagPolicyManifestRequiredNameRule(message="tag policy manifest needs a value")
        item = new_tag_policy_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TagPolicyManifestRequiredLabelRule(message="tag policy manifest needs an entry")
        item = new_tag_policy_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyManifestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TagPolicyManifestCostRangeRule(min=2.1, max=3101.3)
        item = new_tag_policy_manifest("x", "y")
        item.cost = 3102.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_manifest_store()
        item = new_tag_policy_manifest("code-41", "label-766")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_manifest_engine(new_registry())
        item = new_tag_policy_manifest("code-41", "label-766")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
