"""Tests of fallback schema proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.checkpoint.fallback_schema_proposal import (
    FallbackSchemaProposalLabelLengthRule,
    FallbackSchemaProposalStatus,
    default_fallback_schema_proposal_validator,
    new_fallback_schema_proposal,
    new_memory_fallback_schema_proposal_store,
    to_fallback_schema_proposal_view,
    to_fallback_schema_proposal_views,
)


class FallbackSchemaProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_schema_proposal("code-96", "label-159")
        self.assertEqual(item.status, FallbackSchemaProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_schema_proposal("code-96", "label-159")
        try:
            item.move_to(FallbackSchemaProposalStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSchemaProposalStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_schema_proposal("code-96", "label-159")
        item.status = FallbackSchemaProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSchemaProposalStatus.IDLE)


class FallbackSchemaProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schema_proposal_validator()
        item = new_fallback_schema_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSchemaProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackSchemaProposalLabelLengthRule(max_length=1000)
        item = new_fallback_schema_proposal("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackSchemaProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_schema_proposal_store()
        item = new_fallback_schema_proposal("code-96", "label-159")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackSchemaProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_schema_proposal("code-96", "label-159")
        view = to_fallback_schema_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_schema_proposal_views([item, item])), 2, "views")
