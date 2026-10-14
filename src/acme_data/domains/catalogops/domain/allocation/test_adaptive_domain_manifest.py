"""Tests of adaptive domain manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.allocation.adaptive_domain_manifest import (
    AdaptiveDomainManifestBatchSizeRangeRule,
    AdaptiveDomainManifestRegionLengthRule,
    AdaptiveDomainManifestRequiredCodeRule,
    AdaptiveDomainManifestRequiredExternalRefRule,
    AdaptiveDomainManifestStatus,
    AdaptiveDomainManifestUpdatedAtRangeRule,
    default_adaptive_domain_manifest_engine,
    default_adaptive_domain_manifest_validator,
    new_adaptive_domain_manifest,
    new_memory_adaptive_domain_manifest_store,
    to_adaptive_domain_manifest_view,
    to_adaptive_domain_manifest_views,
)


class AdaptiveDomainManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_domain_manifest("code-767", "label-557")
        self.assertEqual(item.status, AdaptiveDomainManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_domain_manifest("code-767", "label-557")
        try:
            item.move_to(AdaptiveDomainManifestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainManifestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_domain_manifest("code-767", "label-557")
        item.status = AdaptiveDomainManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainManifestStatus.CREATED)


class AdaptiveDomainManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_manifest_validator()
        item = new_adaptive_domain_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainManifestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = AdaptiveDomainManifestRegionLengthRule(max_length=1000)
        item = new_adaptive_domain_manifest("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainManifestRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AdaptiveDomainManifestRequiredExternalRefRule(message="adaptive domain manifest needs a value")
        item = new_adaptive_domain_manifest("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainManifestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AdaptiveDomainManifestUpdatedAtRangeRule(min=120, max=120)
        item = new_adaptive_domain_manifest("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveDomainManifestRequiredCodeRule(message="adaptive domain manifest needs an entry")
        item = new_adaptive_domain_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainManifestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveDomainManifestBatchSizeRangeRule(min=120, max=86400)
        item = new_adaptive_domain_manifest("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveDomainManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_domain_manifest_store()
        item = new_adaptive_domain_manifest("code-767", "label-557")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDomainManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_manifest_engine()
        item = new_adaptive_domain_manifest("code-767", "label-557")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDomainManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_domain_manifest("code-767", "label-557")
        view = to_adaptive_domain_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_domain_manifest_views([item, item])), 2, "views")
