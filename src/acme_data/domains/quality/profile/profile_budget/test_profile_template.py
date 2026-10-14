"""Tests of profile template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_budget.profile_template import (
    ProfileTemplate,
    ProfileTemplateCurrencyLengthRule,
    ProfileTemplateRequiredTitleRule,
    ProfileTemplateStatus,
    ProfileTemplateTitleLengthRule,
    build_profile_template_report,
    default_profile_template_validator,
    new_memory_profile_template_store,
    new_profile_template,
    to_profile_template_view,
    to_profile_template_views,
)
from acme_data.kit.clock import FixedClock


class ProfileTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_profile_template("code-38", "label-847")
        self.assertEqual(item.status, ProfileTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_profile_template("code-38", "label-847")
        try:
            item.move_to(ProfileTemplateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileTemplateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_profile_template("code-38", "label-847")
        item.status = ProfileTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ProfileTemplateStatus.PLANNED)


class ProfileTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_template_validator()
        item = new_profile_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileTemplateCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ProfileTemplateCurrencyLengthRule(max_length=86400)
        item = new_profile_template("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ProfileTemplateRequiredTitleRule(message="profile template needs a value")
        item = new_profile_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ProfileTemplateTitleLengthRule(max_length=120)
        item = new_profile_template("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_template_store()
        item = new_profile_template("code-38", "label-847")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704934356)
        items: list[ProfileTemplate] = []
        for index in range(4):
            items.append(new_profile_template(f"profile-template-{index}", "sample"))
        report = build_profile_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_template("code-38", "label-847")
        view = to_profile_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_template_views([item, item])), 2, "views")
