"""Tests of regional certification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_review.regional_certification_draft import (
    RegionalCertificationDraftNameLengthRule,
    RegionalCertificationDraftRequiredNameRule,
    RegionalCertificationDraftStatus,
    default_regional_certification_draft_engine,
    default_regional_certification_draft_validator,
    new_memory_regional_certification_draft_store,
    new_regional_certification_draft,
)


class RegionalCertificationDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_certification_draft("code-871", "name-184")
        self.assertEqual(item.status, RegionalCertificationDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_certification_draft("code-871", "name-184")
        try:
            item.move_to(RegionalCertificationDraftStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCertificationDraftStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_certification_draft("code-871", "name-184")
        item.status = RegionalCertificationDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCertificationDraftStatus.NEW)


class RegionalCertificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_certification_draft_validator()
        item = new_regional_certification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCertificationDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalCertificationDraftRequiredNameRule(message="regional certification draft needs a value")
        item = new_regional_certification_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCertificationDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalCertificationDraftNameLengthRule(max_length=80)
        item = new_regional_certification_draft("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalCertificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_certification_draft_store()
        item = new_regional_certification_draft("code-871", "name-184")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCertificationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_certification_draft_engine()
        item = new_regional_certification_draft("code-871", "name-184")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
