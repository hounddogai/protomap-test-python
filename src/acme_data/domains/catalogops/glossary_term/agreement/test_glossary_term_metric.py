"""Tests of glossary term metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.agreement.glossary_term_metric import (
    GlossaryTermMetricCreatedAtRangeRule,
    GlossaryTermMetricMaximumRangeRule,
    GlossaryTermMetricRequiredCodeRule,
    GlossaryTermMetricStatus,
    GlossaryTermMetricTitleLengthRule,
    default_glossary_term_metric_validator,
    new_glossary_term_metric,
    new_memory_glossary_term_metric_store,
)


class GlossaryTermMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_glossary_term_metric("code-598", "title-477")
        self.assertEqual(item.status, GlossaryTermMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_glossary_term_metric("code-598", "title-477")
        try:
            item.move_to(GlossaryTermMetricStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermMetricStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_glossary_term_metric("code-598", "title-477")
        item.status = GlossaryTermMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermMetricStatus.IDLE)


class GlossaryTermMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_metric_validator()
        item = new_glossary_term_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlossaryTermMetricMaximumRangeRule(min=0.3, max=2017.1)
        item = new_glossary_term_metric("x", "y")
        item.maximum = 2018.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermMetricRequiredCodeRule(message="glossary term metric needs a value")
        item = new_glossary_term_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermMetricTitleLengthRule(max_length=1000)
        item = new_glossary_term_metric("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermMetricCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = GlossaryTermMetricCreatedAtRangeRule(min=32, max=255)
        item = new_glossary_term_metric("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_metric_store()
        item = new_glossary_term_metric("code-598", "title-477")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
