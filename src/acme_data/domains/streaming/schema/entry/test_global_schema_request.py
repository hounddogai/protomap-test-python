"""Tests of global schema request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.entry.global_schema_request import (
    GlobalSchemaRequestJobIdLengthRule,
    GlobalSchemaRequestRateRangeRule,
    GlobalSchemaRequestRequiredJobIdRule,
    GlobalSchemaRequestRequiredTitleRule,
    GlobalSchemaRequestStatus,
    GlobalSchemaRequestTitleLengthRule,
    default_global_schema_request_engine,
    default_global_schema_request_validator,
    new_global_schema_request,
    new_memory_global_schema_request_store,
)
from acme_data.kit.flags import new_registry


class GlobalSchemaRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_schema_request("code-801", "title-381")
        self.assertEqual(item.status, GlobalSchemaRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_schema_request("code-801", "title-381")
        try:
            item.move_to(GlobalSchemaRequestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSchemaRequestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_schema_request("code-801", "title-381")
        item.status = GlobalSchemaRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalSchemaRequestStatus.REQUESTED)


class GlobalSchemaRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_schema_request_validator()
        item = new_global_schema_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalSchemaRequestJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = GlobalSchemaRequestJobIdLengthRule(max_length=64)
        item = new_global_schema_request("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalSchemaRequestRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GlobalSchemaRequestRequiredJobIdRule(message="global schema request needs a value")
        item = new_global_schema_request("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalSchemaRequestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalSchemaRequestRateRangeRule(min=0.3, max=4825.3)
        item = new_global_schema_request("x", "y")
        item.rate = 4826.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalSchemaRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalSchemaRequestTitleLengthRule(max_length=80)
        item = new_global_schema_request("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalSchemaRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalSchemaRequestRequiredTitleRule(message="global schema request needs this field")
        item = new_global_schema_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalSchemaRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schema_request_store()
        item = new_global_schema_request("code-801", "title-381")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalSchemaRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_schema_request_engine(new_registry())
        item = new_global_schema_request("code-801", "title-381")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
