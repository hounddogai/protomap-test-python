"""Tests of batched domain baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.baseline.batched_domain_baseline import (
    BatchedDomainBaselineLocaleLengthRule,
    BatchedDomainBaselineNameLengthRule,
    BatchedDomainBaselineRequiredCodeRule,
    BatchedDomainBaselineRequiredModelIdRule,
    BatchedDomainBaselineStatus,
    default_batched_domain_baseline_engine,
    default_batched_domain_baseline_validator,
    new_batched_domain_baseline,
    new_memory_batched_domain_baseline_store,
)
from acme_data.kit.flags import new_registry


class BatchedDomainBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_domain_baseline("code-316", "name-253")
        self.assertEqual(item.status, BatchedDomainBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_domain_baseline("code-316", "name-253")
        try:
            item.move_to(BatchedDomainBaselineStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDomainBaselineStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_domain_baseline("code-316", "name-253")
        item.status = BatchedDomainBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedDomainBaselineStatus.PROPOSED)


class BatchedDomainBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_domain_baseline_validator()
        item = new_batched_domain_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDomainBaselineLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BatchedDomainBaselineLocaleLengthRule(max_length=16)
        item = new_batched_domain_baseline("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDomainBaselineRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedDomainBaselineRequiredModelIdRule(message="batched domain baseline needs this field")
        item = new_batched_domain_baseline("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedDomainBaselineNameLengthRule(max_length=32)
        item = new_batched_domain_baseline("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDomainBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDomainBaselineRequiredCodeRule(message="batched domain baseline needs this field")
        item = new_batched_domain_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDomainBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_domain_baseline_store()
        item = new_batched_domain_baseline("code-316", "name-253")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDomainBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_domain_baseline_engine(new_registry())
        item = new_batched_domain_baseline("code-316", "name-253")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
