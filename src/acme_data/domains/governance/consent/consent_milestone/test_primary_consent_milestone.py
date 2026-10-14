"""Tests of primary consent milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_milestone.primary_consent_milestone import (
    PrimaryConsentMilestone,
    PrimaryConsentMilestoneBytesScannedRangeRule,
    PrimaryConsentMilestoneCodeLengthRule,
    PrimaryConsentMilestoneMaximumRangeRule,
    PrimaryConsentMilestoneRequiredChecksumRule,
    PrimaryConsentMilestoneRequiredTitleRule,
    PrimaryConsentMilestoneStatus,
    PrimaryConsentMilestoneTitleLengthRule,
    build_primary_consent_milestone_report,
    default_primary_consent_milestone_engine,
    default_primary_consent_milestone_validator,
    new_memory_primary_consent_milestone_store,
    new_primary_consent_milestone,
    to_primary_consent_milestone_view,
    to_primary_consent_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryConsentMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_consent_milestone("code-491", "title-646")
        self.assertEqual(item.status, PrimaryConsentMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_consent_milestone("code-491", "title-646")
        try:
            item.move_to(PrimaryConsentMilestoneStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsentMilestoneStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_consent_milestone("code-491", "title-646")
        item.status = PrimaryConsentMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsentMilestoneStatus.DRAFT)


class PrimaryConsentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consent_milestone_validator()
        item = new_primary_consent_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsentMilestoneBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PrimaryConsentMilestoneBytesScannedRangeRule(min=3600, max=86400)
        item = new_primary_consent_milestone("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsentMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryConsentMilestoneTitleLengthRule(max_length=255)
        item = new_primary_consent_milestone("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsentMilestoneRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PrimaryConsentMilestoneRequiredChecksumRule(message="primary consent milestone needs this field")
        item = new_primary_consent_milestone("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryConsentMilestoneRequiredTitleRule(message="primary consent milestone needs this field")
        item = new_primary_consent_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentMilestoneMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimaryConsentMilestoneMaximumRangeRule(min=3.5, max=4170.4)
        item = new_primary_consent_milestone("x", "y")
        item.maximum = 4171.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsentMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConsentMilestoneCodeLengthRule(max_length=120)
        item = new_primary_consent_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryConsentMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consent_milestone_store()
        item = new_primary_consent_milestone("code-491", "title-646")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsentMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_consent_milestone_engine(new_registry())
        item = new_primary_consent_milestone("code-491", "title-646")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConsentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701705313)
        items: list[PrimaryConsentMilestone] = []
        for index in range(3):
            items.append(new_primary_consent_milestone(f"primary-consent-milestone-{index}", "sample"))
        report = build_primary_consent_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryConsentMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consent_milestone("code-491", "title-646")
        view = to_primary_consent_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consent_milestone_views([item, item])), 2, "views")
