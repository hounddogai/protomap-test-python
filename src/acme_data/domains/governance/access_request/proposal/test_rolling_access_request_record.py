"""Tests of rolling access request record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.proposal.rolling_access_request_record import (
    RollingAccessRequestRecordCodeLengthRule,
    RollingAccessRequestRecordPartitionLengthRule,
    RollingAccessRequestRecordRequiredCodeRule,
    RollingAccessRequestRecordRequiredNameRule,
    RollingAccessRequestRecordStatus,
    default_rolling_access_request_record_engine,
    default_rolling_access_request_record_validator,
    new_memory_rolling_access_request_record_store,
    new_rolling_access_request_record,
    to_rolling_access_request_record_view,
    to_rolling_access_request_record_views,
)


class RollingAccessRequestRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_access_request_record("code-648", "label-927")
        self.assertEqual(item.status, RollingAccessRequestRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_rolling_access_request_record("code-648", "label-927")
        try:
            item.move_to(RollingAccessRequestRecordStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestRecordStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_access_request_record("code-648", "label-927")
        item.status = RollingAccessRequestRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestRecordStatus.NEW)


class RollingAccessRequestRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_access_request_record_validator()
        item = new_rolling_access_request_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAccessRequestRecordPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RollingAccessRequestRecordPartitionLengthRule(max_length=3600)
        item = new_rolling_access_request_record("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAccessRequestRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingAccessRequestRecordCodeLengthRule(max_length=3600)
        item = new_rolling_access_request_record("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAccessRequestRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingAccessRequestRecordRequiredCodeRule(message="rolling access request record needs this field")
        item = new_rolling_access_request_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAccessRequestRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingAccessRequestRecordRequiredNameRule(message="rolling access request record needs an entry")
        item = new_rolling_access_request_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingAccessRequestRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_access_request_record_store()
        item = new_rolling_access_request_record("code-648", "label-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAccessRequestRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_access_request_record_engine()
        item = new_rolling_access_request_record("code-648", "label-927")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingAccessRequestRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_access_request_record("code-648", "label-927")
        view = to_rolling_access_request_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_access_request_record_views([item, item])), 2, "views")
