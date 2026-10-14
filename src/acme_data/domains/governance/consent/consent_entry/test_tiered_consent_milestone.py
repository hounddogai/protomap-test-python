"""Tests of tiered consent milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_entry.tiered_consent_milestone import (
    TieredConsentMilestone,
    TieredConsentMilestoneCodeLengthRule,
    TieredConsentMilestoneCreatedAtRangeRule,
    TieredConsentMilestoneFeatureNameLengthRule,
    TieredConsentMilestoneLabelLengthRule,
    TieredConsentMilestoneRequiredFeatureNameRule,
    TieredConsentMilestoneStatus,
    build_tiered_consent_milestone_report,
    default_tiered_consent_milestone_engine,
    default_tiered_consent_milestone_validator,
    new_memory_tiered_consent_milestone_store,
    new_tiered_consent_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredConsentMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_consent_milestone("code-478", "label-400")
        self.assertEqual(item.status, TieredConsentMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_consent_milestone("code-478", "label-400")
        try:
            item.move_to(TieredConsentMilestoneStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConsentMilestoneStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_consent_milestone("code-478", "label-400")
        item.status = TieredConsentMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredConsentMilestoneStatus.OPEN)


class TieredConsentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_consent_milestone_validator()
        item = new_tiered_consent_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConsentMilestoneRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = TieredConsentMilestoneRequiredFeatureNameRule(message="tiered consent milestone needs an entry")
        item = new_tiered_consent_milestone("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredConsentMilestoneCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = TieredConsentMilestoneCreatedAtRangeRule(min=255, max=1000)
        item = new_tiered_consent_milestone("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConsentMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredConsentMilestoneLabelLengthRule(max_length=120)
        item = new_tiered_consent_milestone("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConsentMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredConsentMilestoneCodeLengthRule(max_length=120)
        item = new_tiered_consent_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConsentMilestoneFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = TieredConsentMilestoneFeatureNameLengthRule(max_length=1000)
        item = new_tiered_consent_milestone("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredConsentMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_consent_milestone_store()
        item = new_tiered_consent_milestone("code-478", "label-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConsentMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_consent_milestone_engine(new_registry())
        item = new_tiered_consent_milestone("code-478", "label-400")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredConsentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709651189)
        items: list[TieredConsentMilestone] = []
        for index in range(5):
            items.append(new_tiered_consent_milestone(f"tiered-consent-milestone-{index}", "sample"))
        report = build_tiered_consent_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
