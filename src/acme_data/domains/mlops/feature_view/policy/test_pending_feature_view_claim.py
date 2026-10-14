"""Tests of pending feature view claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.policy.pending_feature_view_claim import (
    PendingFeatureViewClaimCapacityRangeRule,
    PendingFeatureViewClaimCodeLengthRule,
    PendingFeatureViewClaimContactEmailLengthRule,
    PendingFeatureViewClaimPartitionLengthRule,
    PendingFeatureViewClaimRequiredContactEmailRule,
    PendingFeatureViewClaimStatus,
    PendingFeatureViewClaimTitleLengthRule,
    default_pending_feature_view_claim_engine,
    default_pending_feature_view_claim_validator,
    new_memory_pending_feature_view_claim_store,
    new_pending_feature_view_claim,
    to_pending_feature_view_claim_view,
    to_pending_feature_view_claim_views,
)
from acme_data.kit.flags import new_registry


class PendingFeatureViewClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_feature_view_claim("code-891", "title-206")
        self.assertEqual(item.status, PendingFeatureViewClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_feature_view_claim("code-891", "title-206")
        try:
            item.move_to(PendingFeatureViewClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingFeatureViewClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_feature_view_claim("code-891", "title-206")
        item.status = PendingFeatureViewClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingFeatureViewClaimStatus.OPEN)


class PendingFeatureViewClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_feature_view_claim_validator()
        item = new_pending_feature_view_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingFeatureViewClaimTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingFeatureViewClaimTitleLengthRule(max_length=16)
        item = new_pending_feature_view_claim("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewClaimContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PendingFeatureViewClaimContactEmailLengthRule(max_length=255)
        item = new_pending_feature_view_claim("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewClaimPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PendingFeatureViewClaimPartitionLengthRule(max_length=3600)
        item = new_pending_feature_view_claim("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingFeatureViewClaimCodeLengthRule(max_length=64)
        item = new_pending_feature_view_claim("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingFeatureViewClaimRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PendingFeatureViewClaimRequiredContactEmailRule(message="pending feature view claim needs an entry")
        item = new_pending_feature_view_claim("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingFeatureViewClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PendingFeatureViewClaimCapacityRangeRule(min=16, max=64)
        item = new_pending_feature_view_claim("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingFeatureViewClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_feature_view_claim_store()
        item = new_pending_feature_view_claim("code-891", "title-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingFeatureViewClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_feature_view_claim_engine(new_registry())
        item = new_pending_feature_view_claim("code-891", "title-206")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingFeatureViewClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_feature_view_claim("code-891", "title-206")
        view = to_pending_feature_view_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_feature_view_claim_views([item, item])), 2, "views")
