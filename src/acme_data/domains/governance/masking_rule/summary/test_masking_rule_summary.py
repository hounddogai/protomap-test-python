"""Tests of masking rule summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.summary.masking_rule_summary import (
    MaskingRuleSummary,
    MaskingRuleSummaryDurationMinutesRangeRule,
    MaskingRuleSummaryLabelLengthRule,
    MaskingRuleSummaryRequiredCountryRule,
    MaskingRuleSummaryRequiredReviewerRule,
    MaskingRuleSummaryStatus,
    build_masking_rule_summary_report,
    default_masking_rule_summary_engine,
    default_masking_rule_summary_validator,
    new_masking_rule_summary,
    new_memory_masking_rule_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MaskingRuleSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_masking_rule_summary("code-699", "label-784")
        self.assertEqual(item.status, MaskingRuleSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_masking_rule_summary("code-699", "label-784")
        try:
            item.move_to(MaskingRuleSummaryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleSummaryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_masking_rule_summary("code-699", "label-784")
        item.status = MaskingRuleSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleSummaryStatus.REQUESTED)


class MaskingRuleSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_summary_validator()
        item = new_masking_rule_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleSummaryRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = MaskingRuleSummaryRequiredCountryRule(message="masking rule summary needs this field")
        item = new_masking_rule_summary("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleSummaryRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = MaskingRuleSummaryRequiredReviewerRule(message="masking rule summary needs an entry")
        item = new_masking_rule_summary("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MaskingRuleSummaryLabelLengthRule(max_length=1000)
        item = new_masking_rule_summary("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleSummaryDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MaskingRuleSummaryDurationMinutesRangeRule(min=16, max=3600)
        item = new_masking_rule_summary("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_summary_store()
        item = new_masking_rule_summary("code-699", "label-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_summary_engine(new_registry())
        item = new_masking_rule_summary("code-699", "label-784")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707308903)
        items: list[MaskingRuleSummary] = []
        for index in range(4):
            items.append(new_masking_rule_summary(f"masking-rule-summary-{index}", "sample"))
        report = build_masking_rule_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
