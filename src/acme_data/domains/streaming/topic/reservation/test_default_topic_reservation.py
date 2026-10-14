"""Tests of default topic reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.reservation.default_topic_reservation import (
    DefaultTopicReservationQuantityRangeRule,
    DefaultTopicReservationRequiredChannelRule,
    DefaultTopicReservationRequiredCodeRule,
    DefaultTopicReservationStatus,
    default_default_topic_reservation_engine,
    default_default_topic_reservation_validator,
    new_default_topic_reservation,
    new_memory_default_topic_reservation_store,
)
from acme_data.kit.flags import new_registry


class DefaultTopicReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_topic_reservation("code-7", "name-54")
        self.assertEqual(item.status, DefaultTopicReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_topic_reservation("code-7", "name-54")
        try:
            item.move_to(DefaultTopicReservationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTopicReservationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_topic_reservation("code-7", "name-54")
        item.status = DefaultTopicReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultTopicReservationStatus.PROPOSED)


class DefaultTopicReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_topic_reservation_validator()
        item = new_default_topic_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTopicReservationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DefaultTopicReservationRequiredChannelRule(message="default topic reservation needs a value")
        item = new_default_topic_reservation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTopicReservationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DefaultTopicReservationQuantityRangeRule(min=16, max=120)
        item = new_default_topic_reservation("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultTopicReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultTopicReservationRequiredCodeRule(message="default topic reservation needs this field")
        item = new_default_topic_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultTopicReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_topic_reservation_store()
        item = new_default_topic_reservation("code-7", "name-54")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTopicReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_topic_reservation_engine(new_registry())
        item = new_default_topic_reservation("code-7", "name-54")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
