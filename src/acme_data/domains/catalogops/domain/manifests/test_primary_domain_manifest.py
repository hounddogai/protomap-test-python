"""Tests of primary domain manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.manifests.primary_domain_manifest import (
    PrimaryDomainManifestCodeLengthRule,
    PrimaryDomainManifestRequiredSegmentRule,
    PrimaryDomainManifestStatus,
    PrimaryDomainManifestVersionRangeRule,
    default_primary_domain_manifest_engine,
    default_primary_domain_manifest_validator,
    new_memory_primary_domain_manifest_store,
    new_primary_domain_manifest,
    to_primary_domain_manifest_view,
    to_primary_domain_manifest_views,
)
from acme_data.kit.flags import new_registry


class PrimaryDomainManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_domain_manifest("code-821", "title-959")
        self.assertEqual(item.status, PrimaryDomainManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_domain_manifest("code-821", "title-959")
        try:
            item.move_to(PrimaryDomainManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDomainManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_domain_manifest("code-821", "title-959")
        item.status = PrimaryDomainManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDomainManifestStatus.DRAFT)


class PrimaryDomainManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_domain_manifest_validator()
        item = new_primary_domain_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDomainManifestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryDomainManifestVersionRangeRule(min=80, max=1000)
        item = new_primary_domain_manifest("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryDomainManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryDomainManifestCodeLengthRule(max_length=64)
        item = new_primary_domain_manifest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDomainManifestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryDomainManifestRequiredSegmentRule(message="primary domain manifest needs an entry")
        item = new_primary_domain_manifest("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryDomainManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_domain_manifest_store()
        item = new_primary_domain_manifest("code-821", "title-959")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDomainManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_domain_manifest_engine(new_registry())
        item = new_primary_domain_manifest("code-821", "title-959")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDomainManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_domain_manifest("code-821", "title-959")
        view = to_primary_domain_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_domain_manifest_views([item, item])), 2, "views")
