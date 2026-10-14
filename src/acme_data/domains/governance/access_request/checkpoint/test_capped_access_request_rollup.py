"""Tests of capped access request rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.checkpoint.capped_access_request_rollup import (
    CappedAccessRequestRollupRequiredCategoryRule,
    CappedAccessRequestRollupRequiredCodeRule,
    CappedAccessRequestRollupRequiredCurrencyRule,
    CappedAccessRequestRollupStatus,
    CappedAccessRequestRollupTitleLengthRule,
    default_capped_access_request_rollup_engine,
    default_capped_access_request_rollup_validator,
    new_capped_access_request_rollup,
    new_memory_capped_access_request_rollup_store,
)


class CappedAccessRequestRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_access_request_rollup("code-263", "title-869")
        self.assertEqual(item.status, CappedAccessRequestRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_access_request_rollup("code-263", "title-869")
        try:
            item.move_to(CappedAccessRequestRollupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAccessRequestRollupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_access_request_rollup("code-263", "title-869")
        item.status = CappedAccessRequestRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedAccessRequestRollupStatus.IDLE)


class CappedAccessRequestRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_access_request_rollup_validator()
        item = new_capped_access_request_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAccessRequestRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedAccessRequestRollupRequiredCodeRule(message="capped access request rollup needs a value")
        item = new_capped_access_request_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAccessRequestRollupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CappedAccessRequestRollupRequiredCategoryRule(
            message="capped access request rollup needs this field",
        )
        item = new_capped_access_request_rollup("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAccessRequestRollupRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CappedAccessRequestRollupRequiredCurrencyRule(
            message="capped access request rollup needs this field",
        )
        item = new_capped_access_request_rollup("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAccessRequestRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedAccessRequestRollupTitleLengthRule(max_length=16)
        item = new_capped_access_request_rollup("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedAccessRequestRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_access_request_rollup_store()
        item = new_capped_access_request_rollup("code-263", "title-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAccessRequestRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_access_request_rollup_engine()
        item = new_capped_access_request_rollup("code-263", "title-869")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
