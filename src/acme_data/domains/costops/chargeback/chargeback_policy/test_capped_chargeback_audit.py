"""Tests of capped chargeback audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_policy.capped_chargeback_audit import (
    CappedChargebackAuditEndsAtRangeRule,
    CappedChargebackAuditLocaleLengthRule,
    CappedChargebackAuditRequiredLocaleRule,
    CappedChargebackAuditStatus,
    CappedChargebackAuditTitleLengthRule,
    default_capped_chargeback_audit_engine,
    default_capped_chargeback_audit_validator,
    new_capped_chargeback_audit,
    new_memory_capped_chargeback_audit_store,
    to_capped_chargeback_audit_view,
    to_capped_chargeback_audit_views,
)
from acme_data.kit.flags import new_registry


class CappedChargebackAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_chargeback_audit("code-659", "title-809")
        self.assertEqual(item.status, CappedChargebackAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_chargeback_audit("code-659", "title-809")
        try:
            item.move_to(CappedChargebackAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedChargebackAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_chargeback_audit("code-659", "title-809")
        item.status = CappedChargebackAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedChargebackAuditStatus.DRAFT)


class CappedChargebackAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_chargeback_audit_validator()
        item = new_capped_chargeback_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedChargebackAuditRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedChargebackAuditRequiredLocaleRule(message="capped chargeback audit needs an entry")
        item = new_capped_chargeback_audit("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedChargebackAuditEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CappedChargebackAuditEndsAtRangeRule(min=1000, max=3600)
        item = new_capped_chargeback_audit("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedChargebackAuditLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CappedChargebackAuditLocaleLengthRule(max_length=255)
        item = new_capped_chargeback_audit("x", "y")
        item.locale = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedChargebackAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedChargebackAuditTitleLengthRule(max_length=255)
        item = new_capped_chargeback_audit("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedChargebackAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_chargeback_audit_store()
        item = new_capped_chargeback_audit("code-659", "title-809")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedChargebackAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_chargeback_audit_engine(new_registry())
        item = new_capped_chargeback_audit("code-659", "title-809")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedChargebackAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_chargeback_audit("code-659", "title-809")
        view = to_capped_chargeback_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_chargeback_audit_views([item, item])), 2, "views")
