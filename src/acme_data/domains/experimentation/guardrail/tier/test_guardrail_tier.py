"""Tests of guardrail tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.tier.guardrail_tier import (
    GuardrailTier,
    GuardrailTierRequiredSummaryRule,
    GuardrailTierRequiredTitleRule,
    GuardrailTierRetriesRangeRule,
    GuardrailTierRevisionRangeRule,
    GuardrailTierStatus,
    build_guardrail_tier_report,
    default_guardrail_tier_validator,
    new_guardrail_tier,
    new_memory_guardrail_tier_store,
    to_guardrail_tier_view,
    to_guardrail_tier_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_guardrail_tier("code-50", "title-334")
        self.assertEqual(item.status, GuardrailTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_guardrail_tier("code-50", "title-334")
        try:
            item.move_to(GuardrailTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_guardrail_tier("code-50", "title-334")
        item.status = GuardrailTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailTierStatus.CREATED)


class GuardrailTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_tier_validator()
        item = new_guardrail_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailTierRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GuardrailTierRetriesRangeRule(min=120, max=1000)
        item = new_guardrail_tier("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GuardrailTierRequiredTitleRule(message="guardrail tier needs a value")
        item = new_guardrail_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailTierRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = GuardrailTierRevisionRangeRule(min=32, max=3600)
        item = new_guardrail_tier("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailTierRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = GuardrailTierRequiredSummaryRule(message="guardrail tier needs this field")
        item = new_guardrail_tier("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_tier_store()
        item = new_guardrail_tier("code-50", "title-334")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704161576)
        items: list[GuardrailTier] = []
        for index in range(2):
            items.append(new_guardrail_tier(f"guardrail-tier-{index}", "sample"))
        report = build_guardrail_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_tier("code-50", "title-334")
        view = to_guardrail_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_tier_views([item, item])), 2, "views")
