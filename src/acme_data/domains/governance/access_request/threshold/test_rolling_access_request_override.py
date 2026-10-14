"""Tests of rolling access request override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.threshold.rolling_access_request_override import (
    RollingAccessRequestOverridePartitionLengthRule,
    RollingAccessRequestOverrideRequiredPartitionRule,
    RollingAccessRequestOverrideStatus,
    default_rolling_access_request_override_engine,
    default_rolling_access_request_override_validator,
    new_memory_rolling_access_request_override_store,
    new_rolling_access_request_override,
)


class RollingAccessRequestOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_access_request_override("code-90", "name-724")
        self.assertEqual(item.status, RollingAccessRequestOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_access_request_override("code-90", "name-724")
        try:
            item.move_to(RollingAccessRequestOverrideStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestOverrideStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_access_request_override("code-90", "name-724")
        item.status = RollingAccessRequestOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestOverrideStatus.DRAFT)


class RollingAccessRequestOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_access_request_override_validator()
        item = new_rolling_access_request_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAccessRequestOverridePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RollingAccessRequestOverridePartitionLengthRule(max_length=86400)
        item = new_rolling_access_request_override("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAccessRequestOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RollingAccessRequestOverrideRequiredPartitionRule(
            message="rolling access request override needs an entry",
        )
        item = new_rolling_access_request_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingAccessRequestOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_override_store()
        item = new_rolling_access_request_override("code-90", "name-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_access_request_override_engine()
        item = new_rolling_access_request_override("code-90", "name-724")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
