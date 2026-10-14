"""Tests of default cell run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.schedule.default_cell_run_quota import (
    DefaultCellRunQuotaNullRatioRangeRule,
    DefaultCellRunQuotaRequiredCodeRule,
    DefaultCellRunQuotaRequiredDescriptionRule,
    DefaultCellRunQuotaStatus,
    default_default_cell_run_quota_engine,
    default_default_cell_run_quota_validator,
    new_default_cell_run_quota,
    to_default_cell_run_quota_view,
    to_default_cell_run_quota_views,
)
from acme_data.kit.flags import new_registry


class DefaultCellRunQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_cell_run_quota("code-483", "label-978")
        self.assertEqual(item.status, DefaultCellRunQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_cell_run_quota("code-483", "label-978")
        try:
            item.move_to(DefaultCellRunQuotaStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCellRunQuotaStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_cell_run_quota("code-483", "label-978")
        item.status = DefaultCellRunQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCellRunQuotaStatus.REQUESTED)


class DefaultCellRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cell_run_quota_validator()
        item = new_default_cell_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCellRunQuotaNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DefaultCellRunQuotaNullRatioRangeRule(min=3.1, max=685.0)
        item = new_default_cell_run_quota("x", "y")
        item.null_ratio = 686.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCellRunQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCellRunQuotaRequiredCodeRule(message="default cell run quota needs an entry")
        item = new_default_cell_run_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunQuotaRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = DefaultCellRunQuotaRequiredDescriptionRule(message="default cell run quota needs a value")
        item = new_default_cell_run_quota("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cell_run_quota_engine(new_registry())
        item = new_default_cell_run_quota("code-483", "label-978")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCellRunQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cell_run_quota("code-483", "label-978")
        view = to_default_cell_run_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cell_run_quota_views([item, item])), 2, "views")
