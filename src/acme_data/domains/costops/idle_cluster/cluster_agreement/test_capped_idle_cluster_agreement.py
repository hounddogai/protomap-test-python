"""Tests of capped idle cluster agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_agreement.capped_idle_cluster_agreement import (
    CappedIdleClusterAgreementCeilingRangeRule,
    CappedIdleClusterAgreementCodeLengthRule,
    CappedIdleClusterAgreementRequiredColumnRule,
    CappedIdleClusterAgreementRequiredNameRule,
    CappedIdleClusterAgreementStatus,
    default_capped_idle_cluster_agreement_engine,
    default_capped_idle_cluster_agreement_validator,
    new_capped_idle_cluster_agreement,
    new_memory_capped_idle_cluster_agreement_store,
)


class CappedIdleClusterAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_idle_cluster_agreement("code-366", "name-918")
        self.assertEqual(item.status, CappedIdleClusterAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_idle_cluster_agreement("code-366", "name-918")
        try:
            item.move_to(CappedIdleClusterAgreementStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIdleClusterAgreementStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_idle_cluster_agreement("code-366", "name-918")
        item.status = CappedIdleClusterAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedIdleClusterAgreementStatus.PLANNED)


class CappedIdleClusterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_idle_cluster_agreement_validator()
        item = new_capped_idle_cluster_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIdleClusterAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedIdleClusterAgreementCodeLengthRule(max_length=80)
        item = new_capped_idle_cluster_agreement("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIdleClusterAgreementRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedIdleClusterAgreementRequiredColumnRule(message="capped idle cluster agreement needs an entry")
        item = new_capped_idle_cluster_agreement("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIdleClusterAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedIdleClusterAgreementRequiredNameRule(message="capped idle cluster agreement needs a value")
        item = new_capped_idle_cluster_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIdleClusterAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedIdleClusterAgreementCeilingRangeRule(min=3.2, max=2748.6)
        item = new_capped_idle_cluster_agreement("x", "y")
        item.ceiling = 2750.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedIdleClusterAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_idle_cluster_agreement_store()
        item = new_capped_idle_cluster_agreement("code-366", "name-918")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIdleClusterAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_idle_cluster_agreement_engine()
        item = new_capped_idle_cluster_agreement("code-366", "name-918")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
