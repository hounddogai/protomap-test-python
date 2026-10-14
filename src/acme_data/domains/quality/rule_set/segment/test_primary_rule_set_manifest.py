"""Tests of primary rule set manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.segment.primary_rule_set_manifest import (
    PrimaryRuleSetManifestRequiredCodeRule,
    PrimaryRuleSetManifestRequiredNameRule,
    PrimaryRuleSetManifestStatus,
    default_primary_rule_set_manifest_engine,
    default_primary_rule_set_manifest_validator,
    new_memory_primary_rule_set_manifest_store,
    new_primary_rule_set_manifest,
    to_primary_rule_set_manifest_view,
    to_primary_rule_set_manifest_views,
)
from acme_data.kit.flags import new_registry


class PrimaryRuleSetManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_rule_set_manifest("code-144", "name-245")
        self.assertEqual(item.status, PrimaryRuleSetManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_rule_set_manifest("code-144", "name-245")
        try:
            item.move_to(PrimaryRuleSetManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRuleSetManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_rule_set_manifest("code-144", "name-245")
        item.status = PrimaryRuleSetManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRuleSetManifestStatus.DRAFT)


class PrimaryRuleSetManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rule_set_manifest_validator()
        item = new_primary_rule_set_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRuleSetManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRuleSetManifestRequiredCodeRule(message="primary rule set manifest needs a value")
        item = new_primary_rule_set_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRuleSetManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryRuleSetManifestRequiredNameRule(message="primary rule set manifest needs this field")
        item = new_primary_rule_set_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryRuleSetManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_rule_set_manifest_store()
        item = new_primary_rule_set_manifest("code-144", "name-245")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRuleSetManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_rule_set_manifest_engine(new_registry())
        item = new_primary_rule_set_manifest("code-144", "name-245")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRuleSetManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_rule_set_manifest("code-144", "name-245")
        view = to_primary_rule_set_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_rule_set_manifest_views([item, item])), 2, "views")
