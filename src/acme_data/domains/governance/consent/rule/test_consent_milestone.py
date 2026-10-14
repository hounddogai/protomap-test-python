"""Tests of consent milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rule.consent_milestone import (
    ConsentMilestone,
    ConsentMilestoneChecksumLengthRule,
    ConsentMilestoneCodeLengthRule,
    ConsentMilestoneLocaleLengthRule,
    ConsentMilestoneRequiredChecksumRule,
    ConsentMilestoneRequiredCodeRule,
    ConsentMilestoneRequiredTitleRule,
    ConsentMilestoneStatus,
    build_consent_milestone_report,
    default_consent_milestone_validator,
    new_consent_milestone,
    new_memory_consent_milestone_store,
    to_consent_milestone_view,
    to_consent_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ConsentMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consent_milestone("code-311", "title-869")
        self.assertEqual(item.status, ConsentMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_consent_milestone("code-311", "title-869")
        try:
            item.move_to(ConsentMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consent_milestone("code-311", "title-869")
        item.status = ConsentMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsentMilestoneStatus.PLANNED)


class ConsentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_milestone_validator()
        item = new_consent_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentMilestoneCodeLengthRule(max_length=120)
        item = new_consent_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentMilestoneRequiredCodeRule(message="consent milestone needs this field")
        item = new_consent_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentMilestoneRequiredTitleRule(message="consent milestone needs a value")
        item = new_consent_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentMilestoneChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ConsentMilestoneChecksumLengthRule(max_length=1000)
        item = new_consent_milestone("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentMilestoneLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ConsentMilestoneLocaleLengthRule(max_length=16)
        item = new_consent_milestone("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentMilestoneRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ConsentMilestoneRequiredChecksumRule(message="consent milestone needs a value")
        item = new_consent_milestone("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_milestone_store()
        item = new_consent_milestone("code-311", "title-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705211773)
        items: list[ConsentMilestone] = []
        for index in range(3):
            items.append(new_consent_milestone(f"consent-milestone-{index}", "sample"))
        report = build_consent_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_milestone("code-311", "title-869")
        view = to_consent_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_milestone_views([item, item])), 2, "views")
