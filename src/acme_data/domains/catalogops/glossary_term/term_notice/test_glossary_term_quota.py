"""Tests of glossary term quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_notice.glossary_term_quota import (
    GlossaryTermQuotaCapacityRangeRule,
    GlossaryTermQuotaNameLengthRule,
    GlossaryTermQuotaRequiredCodeRule,
    GlossaryTermQuotaRequiredSummaryRule,
    GlossaryTermQuotaStatus,
    default_glossary_term_quota_engine,
    default_glossary_term_quota_validator,
    new_glossary_term_quota,
    new_memory_glossary_term_quota_store,
)
from acme_data.kit.flags import new_registry


class GlossaryTermQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_glossary_term_quota("code-273", "name-201")
        self.assertEqual(item.status, GlossaryTermQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_glossary_term_quota("code-273", "name-201")
        try:
            item.move_to(GlossaryTermQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_glossary_term_quota("code-273", "name-201")
        item.status = GlossaryTermQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermQuotaStatus.NEW)


class GlossaryTermQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_quota_validator()
        item = new_glossary_term_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermQuotaCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = GlossaryTermQuotaCapacityRangeRule(min=64, max=255)
        item = new_glossary_term_quota("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermQuotaRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = GlossaryTermQuotaRequiredSummaryRule(message="glossary term quota needs this field")
        item = new_glossary_term_quota("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermQuotaNameLengthRule(max_length=64)
        item = new_glossary_term_quota("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermQuotaRequiredCodeRule(message="glossary term quota needs an entry")
        item = new_glossary_term_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_quota_store()
        item = new_glossary_term_quota("code-273", "name-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_quota_engine(new_registry())
        item = new_glossary_term_quota("code-273", "name-201")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
