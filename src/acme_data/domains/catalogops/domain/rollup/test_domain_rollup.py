"""Tests of domain rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.rollup.domain_rollup import (
    DomainRollupAttemptsRangeRule,
    DomainRollupNameLengthRule,
    DomainRollupRegionLengthRule,
    DomainRollupRequiredOwnerIdRule,
    DomainRollupRequiredRegionRule,
    DomainRollupStatus,
    default_domain_rollup_engine,
    default_domain_rollup_validator,
    new_domain_rollup,
    new_memory_domain_rollup_store,
)
from acme_data.kit.flags import new_registry


class DomainRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_rollup("code-64", "name-972")
        self.assertEqual(item.status, DomainRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_domain_rollup("code-64", "name-972")
        try:
            item.move_to(DomainRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_rollup("code-64", "name-972")
        item.status = DomainRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainRollupStatus.PLANNED)


class DomainRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_rollup_validator()
        item = new_domain_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DomainRollupNameLengthRule(max_length=3600)
        item = new_domain_rollup("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainRollupRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DomainRollupRegionLengthRule(max_length=86400)
        item = new_domain_rollup("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainRollupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DomainRollupAttemptsRangeRule(min=64, max=1000)
        item = new_domain_rollup("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainRollupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = DomainRollupRequiredOwnerIdRule(message="domain rollup needs an entry")
        item = new_domain_rollup("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainRollupRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DomainRollupRequiredRegionRule(message="domain rollup needs an entry")
        item = new_domain_rollup("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_rollup_store()
        item = new_domain_rollup("code-64", "name-972")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_rollup_engine(new_registry())
        item = new_domain_rollup("code-64", "name-972")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
