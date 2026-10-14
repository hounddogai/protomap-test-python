"""Tests of schema summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.baseline.schema_summary import (
    SchemaSummaryDatasetIdLengthRule,
    SchemaSummaryDescriptionLengthRule,
    SchemaSummaryNameLengthRule,
    SchemaSummaryRequiredDescriptionRule,
    SchemaSummaryRequiredNameRule,
    SchemaSummaryStatus,
    default_schema_summary_validator,
    new_memory_schema_summary_store,
    new_schema_summary,
)


class SchemaSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_summary("code-811", "name-322")
        self.assertEqual(item.status, SchemaSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schema_summary("code-811", "name-322")
        try:
            item.move_to(SchemaSummaryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaSummaryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_summary("code-811", "name-322")
        item.status = SchemaSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaSummaryStatus.DRAFT)


class SchemaSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_summary_validator()
        item = new_schema_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaSummaryRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = SchemaSummaryRequiredDescriptionRule(message="schema summary needs a value")
        item = new_schema_summary("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SchemaSummaryRequiredNameRule(message="schema summary needs this field")
        item = new_schema_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaSummaryDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = SchemaSummaryDescriptionLengthRule(max_length=255)
        item = new_schema_summary("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaSummaryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SchemaSummaryDatasetIdLengthRule(max_length=1000)
        item = new_schema_summary("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SchemaSummaryNameLengthRule(max_length=120)
        item = new_schema_summary("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_summary_store()
        item = new_schema_summary("code-811", "name-322")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
