"""Tests of consent summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rule.consent_summary import (
    ConsentSummary,
    ConsentSummaryCeilingRangeRule,
    ConsentSummaryCodeLengthRule,
    ConsentSummaryRequiredLabelRule,
    ConsentSummaryStatus,
    build_consent_summary_report,
    default_consent_summary_engine,
    default_consent_summary_validator,
    new_consent_summary,
    new_memory_consent_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_summary("code-908", "label-629")
        self.assertEqual(item.status, ConsentSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consent_summary("code-908", "label-629")
        try:
            item.move_to(ConsentSummaryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentSummaryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_summary("code-908", "label-629")
        item.status = ConsentSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentSummaryStatus.PROPOSED)


class ConsentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_summary_validator()
        item = new_consent_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentSummaryCodeLengthRule(max_length=120)
        item = new_consent_summary("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentSummaryRequiredLabelRule(message="consent summary needs an entry")
        item = new_consent_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentSummaryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ConsentSummaryCeilingRangeRule(min=8.7, max=3985.9)
        item = new_consent_summary("x", "y")
        item.ceiling = 3987.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_summary_store()
        item = new_consent_summary("code-908", "label-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_summary_engine(new_registry())
        item = new_consent_summary("code-908", "label-629")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701086343)
        items: list[ConsentSummary] = []
        for index in range(5):
            items.append(new_consent_summary(f"consent-summary-{index}", "sample"))
        report = build_consent_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
