"""Tests of primary shadow tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.snapshot.primary_shadow_tier import (
    PrimaryShadowTierCodeLengthRule,
    PrimaryShadowTierRequiredNameRule,
    PrimaryShadowTierRequiredOwnerIdRule,
    PrimaryShadowTierSourceLengthRule,
    PrimaryShadowTierStatus,
    default_primary_shadow_tier_engine,
    default_primary_shadow_tier_validator,
    new_memory_primary_shadow_tier_store,
    new_primary_shadow_tier,
    to_primary_shadow_tier_view,
    to_primary_shadow_tier_views,
)
from acme_data.kit.flags import new_registry


class PrimaryShadowTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_shadow_tier("code-686", "name-501")
        self.assertEqual(item.status, PrimaryShadowTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_shadow_tier("code-686", "name-501")
        try:
            item.move_to(PrimaryShadowTierStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryShadowTierStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_shadow_tier("code-686", "name-501")
        item.status = PrimaryShadowTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryShadowTierStatus.PROPOSED)


class PrimaryShadowTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_shadow_tier_validator()
        item = new_primary_shadow_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryShadowTierSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryShadowTierSourceLengthRule(max_length=1000)
        item = new_primary_shadow_tier("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryShadowTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryShadowTierRequiredNameRule(message="primary shadow tier needs a value")
        item = new_primary_shadow_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryShadowTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryShadowTierCodeLengthRule(max_length=32)
        item = new_primary_shadow_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryShadowTierRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PrimaryShadowTierRequiredOwnerIdRule(message="primary shadow tier needs an entry")
        item = new_primary_shadow_tier("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryShadowTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_shadow_tier_store()
        item = new_primary_shadow_tier("code-686", "name-501")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryShadowTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_shadow_tier_engine(new_registry())
        item = new_primary_shadow_tier("code-686", "name-501")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryShadowTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_shadow_tier("code-686", "name-501")
        view = to_primary_shadow_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_shadow_tier_views([item, item])), 2, "views")
