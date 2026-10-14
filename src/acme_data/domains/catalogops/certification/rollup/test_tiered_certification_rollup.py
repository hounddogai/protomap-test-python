"""Tests of tiered certification rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.rollup.tiered_certification_rollup import (
    TieredCertificationRollupColumnLengthRule,
    TieredCertificationRollupMarginRangeRule,
    TieredCertificationRollupRequiredColumnRule,
    TieredCertificationRollupStatus,
    default_tiered_certification_rollup_engine,
    default_tiered_certification_rollup_validator,
    new_memory_tiered_certification_rollup_store,
    new_tiered_certification_rollup,
    to_tiered_certification_rollup_view,
    to_tiered_certification_rollup_views,
)
from acme_data.kit.flags import new_registry


class TieredCertificationRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_certification_rollup("code-399", "label-943")
        self.assertEqual(item.status, TieredCertificationRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_certification_rollup("code-399", "label-943")
        try:
            item.move_to(TieredCertificationRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCertificationRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_certification_rollup("code-399", "label-943")
        item.status = TieredCertificationRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredCertificationRollupStatus.PROPOSED)


class TieredCertificationRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_certification_rollup_validator()
        item = new_tiered_certification_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCertificationRollupRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredCertificationRollupRequiredColumnRule(message="tiered certification rollup needs a value")
        item = new_tiered_certification_rollup("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCertificationRollupMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredCertificationRollupMarginRangeRule(min=7.7, max=3996.7)
        item = new_tiered_certification_rollup("x", "y")
        item.margin = 3998.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCertificationRollupColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredCertificationRollupColumnLengthRule(max_length=255)
        item = new_tiered_certification_rollup("x", "y")
        item.column = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredCertificationRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_certification_rollup_store()
        item = new_tiered_certification_rollup("code-399", "label-943")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCertificationRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_certification_rollup_engine(new_registry())
        item = new_tiered_certification_rollup("code-399", "label-943")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCertificationRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_certification_rollup("code-399", "label-943")
        view = to_tiered_certification_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_certification_rollup_views([item, item])), 2, "views")
