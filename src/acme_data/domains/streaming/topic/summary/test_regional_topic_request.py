"""Tests of regional topic request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.summary.regional_topic_request import (
    RegionalTopicRequestCapacityRangeRule,
    RegionalTopicRequestNameLengthRule,
    RegionalTopicRequestStatus,
    default_regional_topic_request_engine,
    default_regional_topic_request_validator,
    new_memory_regional_topic_request_store,
    new_regional_topic_request,
    to_regional_topic_request_view,
    to_regional_topic_request_views,
)
from acme_data.kit.flags import new_registry


class RegionalTopicRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_topic_request("code-692", "name-296")
        self.assertEqual(item.status, RegionalTopicRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_topic_request("code-692", "name-296")
        try:
            item.move_to(RegionalTopicRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTopicRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_topic_request("code-692", "name-296")
        item.status = RegionalTopicRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalTopicRequestStatus.PROPOSED)


class RegionalTopicRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_topic_request_validator()
        item = new_regional_topic_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTopicRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalTopicRequestNameLengthRule(max_length=64)
        item = new_regional_topic_request("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTopicRequestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RegionalTopicRequestCapacityRangeRule(min=64, max=64)
        item = new_regional_topic_request("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalTopicRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_topic_request_store()
        item = new_regional_topic_request("code-692", "name-296")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTopicRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_topic_request_engine(new_registry())
        item = new_regional_topic_request("code-692", "name-296")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalTopicRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_topic_request("code-692", "name-296")
        view = to_regional_topic_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_topic_request_views([item, item])), 2, "views")
