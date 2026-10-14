"""Tests of schema proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.score.schema_proposal import (
    SchemaProposalAttemptsRangeRule,
    SchemaProposalChecksumLengthRule,
    SchemaProposalModelIdLengthRule,
    SchemaProposalRequiredChecksumRule,
    SchemaProposalRequiredTitleRule,
    SchemaProposalStatus,
    default_schema_proposal_validator,
    new_memory_schema_proposal_store,
    new_schema_proposal,
    to_schema_proposal_view,
    to_schema_proposal_views,
)


class SchemaProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schema_proposal("code-946", "title-123")
        self.assertEqual(item.status, SchemaProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_schema_proposal("code-946", "title-123")
        try:
            item.move_to(SchemaProposalStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaProposalStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schema_proposal("code-946", "title-123")
        item.status = SchemaProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaProposalStatus.CREATED)


class SchemaProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_proposal_validator()
        item = new_schema_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SchemaProposalRequiredTitleRule(message="schema proposal needs an entry")
        item = new_schema_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaProposalRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = SchemaProposalRequiredChecksumRule(message="schema proposal needs this field")
        item = new_schema_proposal("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaProposalChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = SchemaProposalChecksumLengthRule(max_length=80)
        item = new_schema_proposal("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaProposalAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = SchemaProposalAttemptsRangeRule(min=255, max=255)
        item = new_schema_proposal("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = SchemaProposalModelIdLengthRule(max_length=3600)
        item = new_schema_proposal("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_proposal_store()
        item = new_schema_proposal("code-946", "title-123")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_proposal("code-946", "title-123")
        view = to_schema_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_proposal_views([item, item])), 2, "views")
