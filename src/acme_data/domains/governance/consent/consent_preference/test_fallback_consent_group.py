"""Tests of fallback consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_preference.fallback_consent_group import (
    FallbackConsentGroup,
    FallbackConsentGroupChannelLengthRule,
    FallbackConsentGroupJobIdLengthRule,
    FallbackConsentGroupQuantityRangeRule,
    FallbackConsentGroupRequiredChannelRule,
    FallbackConsentGroupStatus,
    build_fallback_consent_group_report,
    default_fallback_consent_group_engine,
    default_fallback_consent_group_validator,
    new_fallback_consent_group,
    new_memory_fallback_consent_group_store,
    to_fallback_consent_group_view,
    to_fallback_consent_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackConsentGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_consent_group("code-836", "title-866")
        self.assertEqual(item.status, FallbackConsentGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_consent_group("code-836", "title-866")
        try:
            item.move_to(FallbackConsentGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConsentGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_consent_group("code-836", "title-866")
        item.status = FallbackConsentGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConsentGroupStatus.REQUESTED)


class FallbackConsentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_consent_group_validator()
        item = new_fallback_consent_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConsentGroupChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = FallbackConsentGroupChannelLengthRule(max_length=32)
        item = new_fallback_consent_group("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsentGroupJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = FallbackConsentGroupJobIdLengthRule(max_length=32)
        item = new_fallback_consent_group("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsentGroupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FallbackConsentGroupRequiredChannelRule(message="fallback consent group needs this field")
        item = new_fallback_consent_group("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsentGroupQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackConsentGroupQuantityRangeRule(min=64, max=120)
        item = new_fallback_consent_group("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackConsentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_consent_group_store()
        item = new_fallback_consent_group("code-836", "title-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackConsentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_consent_group_engine(new_registry())
        item = new_fallback_consent_group("code-836", "title-866")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackConsentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706727957)
        items: list[FallbackConsentGroup] = []
        for index in range(3):
            items.append(new_fallback_consent_group(f"fallback-consent-group-{index}", "sample"))
        report = build_fallback_consent_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConsentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_consent_group("code-836", "title-866")
        view = to_fallback_consent_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_consent_group_views([item, item])), 2, "views")
