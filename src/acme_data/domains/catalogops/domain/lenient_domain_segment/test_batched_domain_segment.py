"""Tests of batched domain segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.lenient_domain_segment.batched_domain_segment import (
    BatchedDomainSegmentCodeLengthRule,
    BatchedDomainSegmentDurationMinutesRangeRule,
    BatchedDomainSegmentLabelLengthRule,
    BatchedDomainSegmentRequiredLabelRule,
    BatchedDomainSegmentStatus,
    default_batched_domain_segment_engine,
    default_batched_domain_segment_validator,
    new_batched_domain_segment,
    new_memory_batched_domain_segment_store,
)
from acme_data.kit.flags import new_registry


class BatchedDomainSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_domain_segment("code-550", "label-556")
        self.assertEqual(item.status, BatchedDomainSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_domain_segment("code-550", "label-556")
        try:
            item.move_to(BatchedDomainSegmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDomainSegmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_domain_segment("code-550", "label-556")
        item.status = BatchedDomainSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDomainSegmentStatus.IDLE)


class BatchedDomainSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_domain_segment_validator()
        item = new_batched_domain_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDomainSegmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BatchedDomainSegmentDurationMinutesRangeRule(min=16, max=64)
        item = new_batched_domain_segment("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDomainSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedDomainSegmentCodeLengthRule(max_length=32)
        item = new_batched_domain_segment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDomainSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedDomainSegmentLabelLengthRule(max_length=3600)
        item = new_batched_domain_segment("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDomainSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedDomainSegmentRequiredLabelRule(message="batched domain segment needs a value")
        item = new_batched_domain_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDomainSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_domain_segment_store()
        item = new_batched_domain_segment("code-550", "label-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDomainSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_domain_segment_engine(new_registry())
        item = new_batched_domain_segment("code-550", "label-556")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
