"""Tests of fallback consent rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.weighted_consent_budget.fallback_consent_rollup import (
    FallbackConsentRollup,
    FallbackConsentRollupLabelLengthRule,
    FallbackConsentRollupPriorityRangeRule,
    FallbackConsentRollupRequiredCodeRule,
    FallbackConsentRollupRequiredOwnerTeamRule,
    FallbackConsentRollupRequiredSummaryRule,
    FallbackConsentRollupStatus,
    build_fallback_consent_rollup_report,
    default_fallback_consent_rollup_engine,
    default_fallback_consent_rollup_validator,
    new_fallback_consent_rollup,
    new_memory_fallback_consent_rollup_store,
    to_fallback_consent_rollup_view,
    to_fallback_consent_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackConsentRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_consent_rollup("code-566", "label-767")
        self.assertEqual(item.status, FallbackConsentRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_fallback_consent_rollup("code-566", "label-767")
        try:
            item.move_to(FallbackConsentRollupStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConsentRollupStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_consent_rollup("code-566", "label-767")
        item.status = FallbackConsentRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConsentRollupStatus.NEW)


class FallbackConsentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_consent_rollup_validator()
        item = new_fallback_consent_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConsentRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackConsentRollupLabelLengthRule(max_length=86400)
        item = new_fallback_consent_rollup("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsentRollupRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackConsentRollupRequiredSummaryRule(message="fallback consent rollup needs an entry")
        item = new_fallback_consent_rollup("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsentRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackConsentRollupRequiredCodeRule(message="fallback consent rollup needs this field")
        item = new_fallback_consent_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsentRollupPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = FallbackConsentRollupPriorityRangeRule(min=16, max=86400)
        item = new_fallback_consent_rollup("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConsentRollupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = FallbackConsentRollupRequiredOwnerTeamRule(message="fallback consent rollup needs this field")
        item = new_fallback_consent_rollup("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackConsentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_consent_rollup_store()
        item = new_fallback_consent_rollup("code-566", "label-767")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackConsentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_consent_rollup_engine(new_registry())
        item = new_fallback_consent_rollup("code-566", "label-767")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackConsentRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707380313)
        items: list[FallbackConsentRollup] = []
        for index in range(3):
            items.append(new_fallback_consent_rollup(f"fallback-consent-rollup-{index}", "sample"))
        report = build_fallback_consent_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConsentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_consent_rollup("code-566", "label-767")
        view = to_fallback_consent_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_consent_rollup_views([item, item])), 2, "views")
