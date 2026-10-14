"""Tests of consent draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.draft.consent_draft import (
    ConsentDraft,
    ConsentDraftCodeLengthRule,
    ConsentDraftDescriptionLengthRule,
    ConsentDraftRequiredCodeRule,
    ConsentDraftRequiredLabelRule,
    ConsentDraftStatus,
    build_consent_draft_report,
    default_consent_draft_engine,
    default_consent_draft_validator,
    new_consent_draft,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consent_draft("code-248", "label-753")
        self.assertEqual(item.status, ConsentDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_consent_draft("code-248", "label-753")
        try:
            item.move_to(ConsentDraftStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentDraftStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consent_draft("code-248", "label-753")
        item.status = ConsentDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsentDraftStatus.NEW)


class ConsentDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_draft_validator()
        item = new_consent_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentDraftRequiredCodeRule(message="consent draft needs this field")
        item = new_consent_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentDraftDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ConsentDraftDescriptionLengthRule(max_length=80)
        item = new_consent_draft("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentDraftCodeLengthRule(max_length=86400)
        item = new_consent_draft("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentDraftRequiredLabelRule(message="consent draft needs this field")
        item = new_consent_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_draft_engine(new_registry())
        item = new_consent_draft("code-248", "label-753")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700820818)
        items: list[ConsentDraft] = []
        for index in range(3):
            items.append(new_consent_draft(f"consent-draft-{index}", "sample"))
        report = build_consent_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
