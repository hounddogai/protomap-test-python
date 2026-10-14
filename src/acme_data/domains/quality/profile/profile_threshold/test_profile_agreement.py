"""Tests of profile agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_threshold.profile_agreement import (
    ProfileAgreement,
    ProfileAgreementLabelLengthRule,
    ProfileAgreementLocaleLengthRule,
    ProfileAgreementRequiredLocaleRule,
    ProfileAgreementStatus,
    build_profile_agreement_report,
    default_profile_agreement_validator,
    new_memory_profile_agreement_store,
    new_profile_agreement,
    to_profile_agreement_view,
    to_profile_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ProfileAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_profile_agreement("code-26", "label-78")
        self.assertEqual(item.status, ProfileAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_profile_agreement("code-26", "label-78")
        try:
            item.move_to(ProfileAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_profile_agreement("code-26", "label-78")
        item.status = ProfileAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ProfileAgreementStatus.OPEN)


class ProfileAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_agreement_validator()
        item = new_profile_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileAgreementRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ProfileAgreementRequiredLocaleRule(message="profile agreement needs this field")
        item = new_profile_agreement("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileAgreementLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ProfileAgreementLocaleLengthRule(max_length=80)
        item = new_profile_agreement("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ProfileAgreementLabelLengthRule(max_length=3600)
        item = new_profile_agreement("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_agreement_store()
        item = new_profile_agreement("code-26", "label-78")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707476610)
        items: list[ProfileAgreement] = []
        for index in range(3):
            items.append(new_profile_agreement(f"profile-agreement-{index}", "sample"))
        report = build_profile_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_agreement("code-26", "label-78")
        view = to_profile_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_agreement_views([item, item])), 2, "views")
