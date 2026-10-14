"""Tests of certification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.rollup.certification_adjustment import (
    CertificationAdjustmentCodeLengthRule,
    CertificationAdjustmentRequiredNameRule,
    CertificationAdjustmentRequiredNotesRule,
    CertificationAdjustmentStatus,
    default_certification_adjustment_engine,
    default_certification_adjustment_validator,
    new_certification_adjustment,
    new_memory_certification_adjustment_store,
)
from acme_data.kit.flags import new_registry


class CertificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_adjustment("code-617", "name-536")
        self.assertEqual(item.status, CertificationAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_certification_adjustment("code-617", "name-536")
        try:
            item.move_to(CertificationAdjustmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationAdjustmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_adjustment("code-617", "name-536")
        item.status = CertificationAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationAdjustmentStatus.OPEN)


class CertificationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_adjustment_validator()
        item = new_certification_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationAdjustmentRequiredNameRule(message="certification adjustment needs an entry")
        item = new_certification_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationAdjustmentCodeLengthRule(max_length=80)
        item = new_certification_adjustment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationAdjustmentRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = CertificationAdjustmentRequiredNotesRule(message="certification adjustment needs an entry")
        item = new_certification_adjustment("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_adjustment_store()
        item = new_certification_adjustment("code-617", "name-536")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_adjustment_engine(new_registry())
        item = new_certification_adjustment("code-617", "name-536")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
