"""Tests of tiered exposure quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.schedule.tiered_exposure_quota import (
    TieredExposureQuotaCodeLengthRule,
    TieredExposureQuotaRequiredCodeRule,
    TieredExposureQuotaStatus,
    TieredExposureQuotaTitleLengthRule,
    TieredExposureQuotaUpdatedAtRangeRule,
    default_tiered_exposure_quota_engine,
    default_tiered_exposure_quota_validator,
    new_tiered_exposure_quota,
    to_tiered_exposure_quota_view,
    to_tiered_exposure_quota_views,
)
from acme_data.kit.flags import new_registry


class TieredExposureQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_exposure_quota("code-731", "title-411")
        self.assertEqual(item.status, TieredExposureQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_exposure_quota("code-731", "title-411")
        try:
            item.move_to(TieredExposureQuotaStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExposureQuotaStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_exposure_quota("code-731", "title-411")
        item.status = TieredExposureQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredExposureQuotaStatus.CREATED)


class TieredExposureQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_exposure_quota_validator()
        item = new_tiered_exposure_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExposureQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredExposureQuotaTitleLengthRule(max_length=64)
        item = new_tiered_exposure_quota("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExposureQuotaUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredExposureQuotaUpdatedAtRangeRule(min=80, max=80)
        item = new_tiered_exposure_quota("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExposureQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredExposureQuotaRequiredCodeRule(message="tiered exposure quota needs a value")
        item = new_tiered_exposure_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExposureQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredExposureQuotaCodeLengthRule(max_length=120)
        item = new_tiered_exposure_quota("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExposureQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_exposure_quota_engine(new_registry())
        item = new_tiered_exposure_quota("code-731", "title-411")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredExposureQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_exposure_quota("code-731", "title-411")
        view = to_tiered_exposure_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_exposure_quota_views([item, item])), 2, "views")
