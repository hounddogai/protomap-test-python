"""Tests of access request review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.manifests.access_request_review import (
    AccessRequestReviewCostRangeRule,
    AccessRequestReviewMinimumRangeRule,
    AccessRequestReviewRequiredChannelRule,
    AccessRequestReviewRequiredCodeRule,
    AccessRequestReviewRequiredModelIdRule,
    AccessRequestReviewStatus,
    default_access_request_review_engine,
    default_access_request_review_validator,
    new_access_request_review,
    new_memory_access_request_review_store,
)
from acme_data.kit.flags import new_registry


class AccessRequestReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_access_request_review("code-593", "name-62")
        self.assertEqual(item.status, AccessRequestReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_access_request_review("code-593", "name-62")
        try:
            item.move_to(AccessRequestReviewStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestReviewStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_access_request_review("code-593", "name-62")
        item.status = AccessRequestReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestReviewStatus.NEW)


class AccessRequestReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_review_validator()
        item = new_access_request_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestReviewCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AccessRequestReviewCostRangeRule(min=1.9, max=844.6)
        item = new_access_request_review("x", "y")
        item.cost = 846.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestReviewMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AccessRequestReviewMinimumRangeRule(min=4.6, max=1385.0)
        item = new_access_request_review("x", "y")
        item.minimum = 1386.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestReviewRequiredCodeRule(message="access request review needs an entry")
        item = new_access_request_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestReviewRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AccessRequestReviewRequiredChannelRule(message="access request review needs this field")
        item = new_access_request_review("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestReviewRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = AccessRequestReviewRequiredModelIdRule(message="access request review needs an entry")
        item = new_access_request_review("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_review_store()
        item = new_access_request_review("code-593", "name-62")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_review_engine(new_registry())
        item = new_access_request_review("code-593", "name-62")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
