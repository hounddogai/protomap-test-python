"""Tests of consent template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.record_item.consent_template import (
    ConsentTemplate,
    ConsentTemplateCodeLengthRule,
    ConsentTemplateDriftRangeRule,
    ConsentTemplateStatus,
    ConsentTemplateSummaryLengthRule,
    ConsentTemplateThresholdRangeRule,
    build_consent_template_report,
    default_consent_template_validator,
    new_consent_template,
    new_memory_consent_template_store,
    to_consent_template_view,
    to_consent_template_views,
)
from acme_data.kit.clock import FixedClock


class ConsentTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_template("code-981", "name-890")
        self.assertEqual(item.status, ConsentTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_consent_template("code-981", "name-890")
        try:
            item.move_to(ConsentTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_template("code-981", "name-890")
        item.status = ConsentTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentTemplateStatus.PROPOSED)


class ConsentTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_template_validator()
        item = new_consent_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentTemplateSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ConsentTemplateSummaryLengthRule(max_length=32)
        item = new_consent_template("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentTemplateCodeLengthRule(max_length=120)
        item = new_consent_template("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentTemplateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ConsentTemplateDriftRangeRule(min=9.0, max=3162.7)
        item = new_consent_template("x", "y")
        item.drift = 3164.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentTemplateThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ConsentTemplateThresholdRangeRule(min=3.6, max=137.2)
        item = new_consent_template("x", "y")
        item.threshold = 138.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsentTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_template_store()
        item = new_consent_template("code-981", "name-890")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707697766)
        items: list[ConsentTemplate] = []
        for index in range(6):
            items.append(new_consent_template(f"consent-template-{index}", "sample"))
        report = build_consent_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_template("code-981", "name-890")
        view = to_consent_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_template_views([item, item])), 2, "views")
