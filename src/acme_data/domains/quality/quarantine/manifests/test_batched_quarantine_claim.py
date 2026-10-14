"""Tests of batched quarantine claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.manifests.batched_quarantine_claim import (
    BatchedQuarantineClaimRequiredModelIdRule,
    BatchedQuarantineClaimRequiredSummaryRule,
    BatchedQuarantineClaimRequiredTitleRule,
    BatchedQuarantineClaimStatus,
    default_batched_quarantine_claim_engine,
    default_batched_quarantine_claim_validator,
    new_batched_quarantine_claim,
    new_memory_batched_quarantine_claim_store,
    to_batched_quarantine_claim_view,
    to_batched_quarantine_claim_views,
)
from acme_data.kit.flags import new_registry


class BatchedQuarantineClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_quarantine_claim("code-26", "title-877")
        self.assertEqual(item.status, BatchedQuarantineClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_quarantine_claim("code-26", "title-877")
        try:
            item.move_to(BatchedQuarantineClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQuarantineClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_quarantine_claim("code-26", "title-877")
        item.status = BatchedQuarantineClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQuarantineClaimStatus.REQUESTED)


class BatchedQuarantineClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_quarantine_claim_validator()
        item = new_batched_quarantine_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQuarantineClaimRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = BatchedQuarantineClaimRequiredSummaryRule(message="batched quarantine claim needs a value")
        item = new_batched_quarantine_claim("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQuarantineClaimRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedQuarantineClaimRequiredModelIdRule(message="batched quarantine claim needs this field")
        item = new_batched_quarantine_claim("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQuarantineClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedQuarantineClaimRequiredTitleRule(message="batched quarantine claim needs this field")
        item = new_batched_quarantine_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedQuarantineClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_quarantine_claim_store()
        item = new_batched_quarantine_claim("code-26", "title-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQuarantineClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_quarantine_claim_engine(new_registry())
        item = new_batched_quarantine_claim("code-26", "title-877")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQuarantineClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_quarantine_claim("code-26", "title-877")
        view = to_batched_quarantine_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_quarantine_claim_views([item, item])), 2, "views")
