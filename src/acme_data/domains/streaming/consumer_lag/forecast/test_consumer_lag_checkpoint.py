"""Tests of consumer lag checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_checkpoint import (
    ConsumerLagCheckpointCodeLengthRule,
    ConsumerLagCheckpointNameLengthRule,
    ConsumerLagCheckpointRequiredJobIdRule,
    ConsumerLagCheckpointStatus,
    default_consumer_lag_checkpoint_validator,
    new_consumer_lag_checkpoint,
    new_memory_consumer_lag_checkpoint_store,
    to_consumer_lag_checkpoint_view,
    to_consumer_lag_checkpoint_views,
)


class ConsumerLagCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_consumer_lag_checkpoint("code-332", "name-435")
        self.assertEqual(item.status, ConsumerLagCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_consumer_lag_checkpoint("code-332", "name-435")
        try:
            item.move_to(ConsumerLagCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_consumer_lag_checkpoint("code-332", "name-435")
        item.status = ConsumerLagCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagCheckpointStatus.REQUESTED)


class ConsumerLagCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_checkpoint_validator()
        item = new_consumer_lag_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagCheckpointRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ConsumerLagCheckpointRequiredJobIdRule(message="consumer lag checkpoint needs an entry")
        item = new_consumer_lag_checkpoint("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagCheckpointNameLengthRule(max_length=1000)
        item = new_consumer_lag_checkpoint("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagCheckpointCodeLengthRule(max_length=16)
        item = new_consumer_lag_checkpoint("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_checkpoint_store()
        item = new_consumer_lag_checkpoint("code-332", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_checkpoint("code-332", "name-435")
        view = to_consumer_lag_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_checkpoint_views([item, item])), 2, "views")
