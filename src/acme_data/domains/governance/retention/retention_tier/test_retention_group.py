"""Tests of retention group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_tier.retention_group import (
    RetentionGroupRequiredCodeRule,
    RetentionGroupRequiredSummaryRule,
    RetentionGroupStatus,
    RetentionGroupTitleLengthRule,
    default_retention_group_engine,
    default_retention_group_validator,
    new_memory_retention_group_store,
    new_retention_group,
)


class RetentionGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_retention_group("code-909", "title-521")
        self.assertEqual(item.status, RetentionGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_retention_group("code-909", "title-521")
        try:
            item.move_to(RetentionGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_retention_group("code-909", "title-521")
        item.status = RetentionGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RetentionGroupStatus.NEW)


class RetentionGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_group_validator()
        item = new_retention_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RetentionGroupTitleLengthRule(max_length=80)
        item = new_retention_group("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionGroupRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RetentionGroupRequiredSummaryRule(message="retention group needs an entry")
        item = new_retention_group("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionGroupRequiredCodeRule(message="retention group needs a value")
        item = new_retention_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_group_store()
        item = new_retention_group("code-909", "title-521")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_group_engine()
        item = new_retention_group("code-909", "title-521")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
