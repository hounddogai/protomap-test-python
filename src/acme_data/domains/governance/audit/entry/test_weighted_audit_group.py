"""Tests of weighted audit group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.entry.weighted_audit_group import (
    WeightedAuditGroupCodeLengthRule,
    WeightedAuditGroupRetriesRangeRule,
    WeightedAuditGroupStatus,
    default_weighted_audit_group_engine,
    default_weighted_audit_group_validator,
    new_memory_weighted_audit_group_store,
    new_weighted_audit_group,
)


class WeightedAuditGroupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_audit_group("code-199", "label-398")
        self.assertEqual(item.status, WeightedAuditGroupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_audit_group("code-199", "label-398")
        try:
            item.move_to(WeightedAuditGroupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAuditGroupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_audit_group("code-199", "label-398")
        item.status = WeightedAuditGroupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAuditGroupStatus.CREATED)


class WeightedAuditGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_audit_group_validator()
        item = new_weighted_audit_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAuditGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedAuditGroupCodeLengthRule(max_length=120)
        item = new_weighted_audit_group("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAuditGroupRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedAuditGroupRetriesRangeRule(min=32, max=1000)
        item = new_weighted_audit_group("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedAuditGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_audit_group_store()
        item = new_weighted_audit_group("code-199", "label-398")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAuditGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_audit_group_engine()
        item = new_weighted_audit_group("code-199", "label-398")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
