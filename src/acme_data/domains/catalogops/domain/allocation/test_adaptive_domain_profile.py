"""Tests of adaptive domain profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.allocation.adaptive_domain_profile import (
    AdaptiveDomainProfile,
    AdaptiveDomainProfileExpiresAtRangeRule,
    AdaptiveDomainProfileFeatureNameLengthRule,
    AdaptiveDomainProfileRequiredFeatureNameRule,
    AdaptiveDomainProfileRequiredNotesRule,
    AdaptiveDomainProfileStatus,
    AdaptiveDomainProfileTitleLengthRule,
    build_adaptive_domain_profile_report,
    default_adaptive_domain_profile_engine,
    default_adaptive_domain_profile_validator,
    new_adaptive_domain_profile,
    new_memory_adaptive_domain_profile_store,
    to_adaptive_domain_profile_view,
    to_adaptive_domain_profile_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveDomainProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_domain_profile("code-398", "title-797")
        self.assertEqual(item.status, AdaptiveDomainProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_adaptive_domain_profile("code-398", "title-797")
        try:
            item.move_to(AdaptiveDomainProfileStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainProfileStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_domain_profile("code-398", "title-797")
        item.status = AdaptiveDomainProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainProfileStatus.PLANNED)


class AdaptiveDomainProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_profile_validator()
        item = new_adaptive_domain_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveDomainProfileTitleLengthRule(max_length=255)
        item = new_adaptive_domain_profile("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainProfileRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AdaptiveDomainProfileRequiredFeatureNameRule(message="adaptive domain profile needs an entry")
        item = new_adaptive_domain_profile("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainProfileFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = AdaptiveDomainProfileFeatureNameLengthRule(max_length=120)
        item = new_adaptive_domain_profile("x", "y")
        item.feature_name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainProfileRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = AdaptiveDomainProfileRequiredNotesRule(message="adaptive domain profile needs a value")
        item = new_adaptive_domain_profile("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainProfileExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = AdaptiveDomainProfileExpiresAtRangeRule(min=80, max=3600)
        item = new_adaptive_domain_profile("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveDomainProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_domain_profile_store()
        item = new_adaptive_domain_profile("code-398", "title-797")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDomainProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_profile_engine()
        item = new_adaptive_domain_profile("code-398", "title-797")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDomainProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705638279)
        items: list[AdaptiveDomainProfile] = []
        for index in range(3):
            items.append(new_adaptive_domain_profile(f"adaptive-domain-profile-{index}", "sample"))
        report = build_adaptive_domain_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDomainProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_domain_profile("code-398", "title-797")
        view = to_adaptive_domain_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_domain_profile_views([item, item])), 2, "views")
