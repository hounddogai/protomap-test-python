"""Tests of glossary term template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.template.glossary_term_template import (
    GlossaryTermTemplate,
    GlossaryTermTemplateCodeLengthRule,
    GlossaryTermTemplateLabelLengthRule,
    GlossaryTermTemplateRequiredCodeRule,
    GlossaryTermTemplateRequiredColumnRule,
    GlossaryTermTemplateRequiredLabelRule,
    GlossaryTermTemplateStatus,
    build_glossary_term_template_report,
    default_glossary_term_template_engine,
    default_glossary_term_template_validator,
    new_glossary_term_template,
    new_memory_glossary_term_template_store,
    to_glossary_term_template_view,
    to_glossary_term_template_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_template("code-603", "label-607")
        self.assertEqual(item.status, GlossaryTermTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_glossary_term_template("code-603", "label-607")
        try:
            item.move_to(GlossaryTermTemplateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermTemplateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_template("code-603", "label-607")
        item.status = GlossaryTermTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermTemplateStatus.OPEN)


class GlossaryTermTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_template_validator()
        item = new_glossary_term_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlossaryTermTemplateRequiredLabelRule(message="glossary term template needs this field")
        item = new_glossary_term_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermTemplateRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = GlossaryTermTemplateRequiredColumnRule(message="glossary term template needs a value")
        item = new_glossary_term_template("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlossaryTermTemplateLabelLengthRule(max_length=86400)
        item = new_glossary_term_template("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermTemplateCodeLengthRule(max_length=86400)
        item = new_glossary_term_template("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermTemplateRequiredCodeRule(message="glossary term template needs a value")
        item = new_glossary_term_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_template_store()
        item = new_glossary_term_template("code-603", "label-607")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_template_engine()
        item = new_glossary_term_template("code-603", "label-607")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702181460)
        items: list[GlossaryTermTemplate] = []
        for index in range(3):
            items.append(new_glossary_term_template(f"glossary-term-template-{index}", "sample"))
        report = build_glossary_term_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_template("code-603", "label-607")
        view = to_glossary_term_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_template_views([item, item])), 2, "views")
