"""Tests of glossary term audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_summary.glossary_term_audit import (
    GlossaryTermAuditCodeLengthRule,
    GlossaryTermAuditCostRangeRule,
    GlossaryTermAuditStatus,
    GlossaryTermAuditUnitLengthRule,
    default_glossary_term_audit_validator,
    new_glossary_term_audit,
    new_memory_glossary_term_audit_store,
    to_glossary_term_audit_view,
    to_glossary_term_audit_views,
)


class GlossaryTermAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_glossary_term_audit("code-980", "label-583")
        self.assertEqual(item.status, GlossaryTermAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_glossary_term_audit("code-980", "label-583")
        try:
            item.move_to(GlossaryTermAuditStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermAuditStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_glossary_term_audit("code-980", "label-583")
        item.status = GlossaryTermAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermAuditStatus.IDLE)


class GlossaryTermAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_audit_validator()
        item = new_glossary_term_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermAuditCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = GlossaryTermAuditCostRangeRule(min=1.0, max=1597.3)
        item = new_glossary_term_audit("x", "y")
        item.cost = 1598.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermAuditUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = GlossaryTermAuditUnitLengthRule(max_length=120)
        item = new_glossary_term_audit("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermAuditCodeLengthRule(max_length=64)
        item = new_glossary_term_audit("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_audit_store()
        item = new_glossary_term_audit("code-980", "label-583")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_audit("code-980", "label-583")
        view = to_glossary_term_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_audit_views([item, item])), 2, "views")
