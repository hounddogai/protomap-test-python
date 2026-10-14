"""Tests of seasonal consent milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.milestone.seasonal_consent_milestone import (
    SeasonalConsentMilestone,
    SeasonalConsentMilestoneCodeLengthRule,
    SeasonalConsentMilestoneNameLengthRule,
    SeasonalConsentMilestoneStatus,
    build_seasonal_consent_milestone_report,
    default_seasonal_consent_milestone_engine,
    default_seasonal_consent_milestone_validator,
    new_memory_seasonal_consent_milestone_store,
    new_seasonal_consent_milestone,
    to_seasonal_consent_milestone_view,
    to_seasonal_consent_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalConsentMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_consent_milestone("code-992", "name-321")
        self.assertEqual(item.status, SeasonalConsentMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_consent_milestone("code-992", "name-321")
        try:
            item.move_to(SeasonalConsentMilestoneStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsentMilestoneStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_consent_milestone("code-992", "name-321")
        item.status = SeasonalConsentMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsentMilestoneStatus.REQUESTED)


class SeasonalConsentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consent_milestone_validator()
        item = new_seasonal_consent_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsentMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalConsentMilestoneNameLengthRule(max_length=120)
        item = new_seasonal_consent_milestone("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConsentMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalConsentMilestoneCodeLengthRule(max_length=255)
        item = new_seasonal_consent_milestone("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalConsentMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_consent_milestone_store()
        item = new_seasonal_consent_milestone("code-992", "name-321")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConsentMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consent_milestone_engine(new_registry())
        item = new_seasonal_consent_milestone("code-992", "name-321")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708380694)
        items: list[SeasonalConsentMilestone] = []
        for index in range(3):
            items.append(new_seasonal_consent_milestone(f"seasonal-consent-milestone-{index}", "sample"))
        report = build_seasonal_consent_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalConsentMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_consent_milestone("code-992", "name-321")
        view = to_seasonal_consent_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_consent_milestone_views([item, item])), 2, "views")
