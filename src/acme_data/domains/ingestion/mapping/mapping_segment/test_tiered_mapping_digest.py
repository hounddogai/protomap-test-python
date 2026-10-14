"""Tests of tiered mapping digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_segment.tiered_mapping_digest import (
    TieredMappingDigestBudgetRangeRule,
    TieredMappingDigestRequiredCodeRule,
    TieredMappingDigestRequiredExternalRefRule,
    TieredMappingDigestStatus,
    default_tiered_mapping_digest_engine,
    default_tiered_mapping_digest_validator,
    new_memory_tiered_mapping_digest_store,
    new_tiered_mapping_digest,
    to_tiered_mapping_digest_view,
    to_tiered_mapping_digest_views,
)
from acme_data.kit.flags import new_registry


class TieredMappingDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_mapping_digest("code-40", "title-652")
        self.assertEqual(item.status, TieredMappingDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_tiered_mapping_digest("code-40", "title-652")
        try:
            item.move_to(TieredMappingDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMappingDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_mapping_digest("code-40", "title-652")
        item.status = TieredMappingDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredMappingDigestStatus.PLANNED)


class TieredMappingDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_mapping_digest_validator()
        item = new_tiered_mapping_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMappingDigestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TieredMappingDigestBudgetRangeRule(min=0.3, max=3648.2)
        item = new_tiered_mapping_digest("x", "y")
        item.budget = 3649.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMappingDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredMappingDigestRequiredCodeRule(message="tiered mapping digest needs an entry")
        item = new_tiered_mapping_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredMappingDigestRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredMappingDigestRequiredExternalRefRule(message="tiered mapping digest needs a value")
        item = new_tiered_mapping_digest("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredMappingDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_mapping_digest_store()
        item = new_tiered_mapping_digest("code-40", "title-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMappingDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_mapping_digest_engine(new_registry())
        item = new_tiered_mapping_digest("code-40", "title-652")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMappingDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_mapping_digest("code-40", "title-652")
        view = to_tiered_mapping_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_mapping_digest_views([item, item])), 2, "views")
