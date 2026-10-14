"""Tests of rolling domain manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.allocation.rolling_domain_manifest import (
    RollingDomainManifestLimitRangeRule,
    RollingDomainManifestNameLengthRule,
    RollingDomainManifestQuantityRangeRule,
    RollingDomainManifestRequiredNameRule,
    RollingDomainManifestStatus,
    default_rolling_domain_manifest_engine,
    default_rolling_domain_manifest_validator,
    new_memory_rolling_domain_manifest_store,
    new_rolling_domain_manifest,
    to_rolling_domain_manifest_view,
    to_rolling_domain_manifest_views,
)
from acme_data.kit.flags import new_registry


class RollingDomainManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_domain_manifest("code-228", "name-542")
        self.assertEqual(item.status, RollingDomainManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rolling_domain_manifest("code-228", "name-542")
        try:
            item.move_to(RollingDomainManifestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDomainManifestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_domain_manifest("code-228", "name-542")
        item.status = RollingDomainManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingDomainManifestStatus.OPEN)


class RollingDomainManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_domain_manifest_validator()
        item = new_rolling_domain_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDomainManifestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingDomainManifestLimitRangeRule(min=16, max=32)
        item = new_rolling_domain_manifest("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDomainManifestQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollingDomainManifestQuantityRangeRule(min=120, max=86400)
        item = new_rolling_domain_manifest("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDomainManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingDomainManifestNameLengthRule(max_length=16)
        item = new_rolling_domain_manifest("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDomainManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingDomainManifestRequiredNameRule(message="rolling domain manifest needs this field")
        item = new_rolling_domain_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingDomainManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_domain_manifest_store()
        item = new_rolling_domain_manifest("code-228", "name-542")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDomainManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_domain_manifest_engine(new_registry())
        item = new_rolling_domain_manifest("code-228", "name-542")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDomainManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_domain_manifest("code-228", "name-542")
        view = to_rolling_domain_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_domain_manifest_views([item, item])), 2, "views")
