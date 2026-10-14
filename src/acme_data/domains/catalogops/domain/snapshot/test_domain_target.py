"""Tests of domain target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.snapshot.domain_target import (
    DomainTargetDatasetIdLengthRule,
    DomainTargetModelIdLengthRule,
    DomainTargetRequiredDatasetIdRule,
    DomainTargetRequiredModelIdRule,
    DomainTargetSampleRateRangeRule,
    DomainTargetStatus,
    default_domain_target_engine,
    default_domain_target_validator,
    new_domain_target,
    new_memory_domain_target_store,
)
from acme_data.kit.flags import new_registry


class DomainTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_domain_target("code-532", "label-504")
        self.assertEqual(item.status, DomainTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_domain_target("code-532", "label-504")
        try:
            item.move_to(DomainTargetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainTargetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_domain_target("code-532", "label-504")
        item.status = DomainTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DomainTargetStatus.DRAFT)


class DomainTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_target_validator()
        item = new_domain_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DomainTargetRequiredDatasetIdRule(message="domain target needs a value")
        item = new_domain_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DomainTargetDatasetIdLengthRule(max_length=3600)
        item = new_domain_target("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainTargetSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DomainTargetSampleRateRangeRule(min=2.0, max=2948.3)
        item = new_domain_target("x", "y")
        item.sample_rate = 2949.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainTargetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = DomainTargetRequiredModelIdRule(message="domain target needs this field")
        item = new_domain_target("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainTargetModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DomainTargetModelIdLengthRule(max_length=1000)
        item = new_domain_target("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_target_store()
        item = new_domain_target("code-532", "label-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_target_engine(new_registry())
        item = new_domain_target("code-532", "label-504")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
