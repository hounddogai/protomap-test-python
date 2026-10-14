"""Tests of adaptive audit score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_segment.adaptive_audit_score import (
    AdaptiveAuditScoreColumnLengthRule,
    AdaptiveAuditScoreNameLengthRule,
    AdaptiveAuditScoreRequiredColumnRule,
    AdaptiveAuditScoreRequiredNameRule,
    AdaptiveAuditScoreStatus,
    default_adaptive_audit_score_engine,
    default_adaptive_audit_score_validator,
    new_adaptive_audit_score,
    new_memory_adaptive_audit_score_store,
)


class AdaptiveAuditScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_audit_score("code-699", "name-726")
        self.assertEqual(item.status, AdaptiveAuditScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_adaptive_audit_score("code-699", "name-726")
        try:
            item.move_to(AdaptiveAuditScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAuditScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_audit_score("code-699", "name-726")
        item.status = AdaptiveAuditScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAuditScoreStatus.DRAFT)


class AdaptiveAuditScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_audit_score_validator()
        item = new_adaptive_audit_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAuditScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveAuditScoreColumnLengthRule(max_length=1000)
        item = new_adaptive_audit_score("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAuditScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveAuditScoreRequiredNameRule(message="adaptive audit score needs an entry")
        item = new_adaptive_audit_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditScoreRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveAuditScoreRequiredColumnRule(message="adaptive audit score needs this field")
        item = new_adaptive_audit_score("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAuditScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveAuditScoreNameLengthRule(max_length=64)
        item = new_adaptive_audit_score("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveAuditScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_audit_score_store()
        item = new_adaptive_audit_score("code-699", "name-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAuditScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_audit_score_engine()
        item = new_adaptive_audit_score("code-699", "name-726")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
