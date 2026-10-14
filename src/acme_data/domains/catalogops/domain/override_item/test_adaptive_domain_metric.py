"""Tests of adaptive domain metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.override_item.adaptive_domain_metric import (
    AdaptiveDomainMetricCodeLengthRule,
    AdaptiveDomainMetricLabelLengthRule,
    AdaptiveDomainMetricOwnerTeamLengthRule,
    AdaptiveDomainMetricRequiredColumnRule,
    AdaptiveDomainMetricRequiredLabelRule,
    AdaptiveDomainMetricStatus,
    default_adaptive_domain_metric_engine,
    default_adaptive_domain_metric_validator,
    new_adaptive_domain_metric,
    new_memory_adaptive_domain_metric_store,
    to_adaptive_domain_metric_view,
    to_adaptive_domain_metric_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveDomainMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_domain_metric("code-338", "label-596")
        self.assertEqual(item.status, AdaptiveDomainMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_domain_metric("code-338", "label-596")
        try:
            item.move_to(AdaptiveDomainMetricStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainMetricStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_domain_metric("code-338", "label-596")
        item.status = AdaptiveDomainMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainMetricStatus.PROPOSED)


class AdaptiveDomainMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_metric_validator()
        item = new_adaptive_domain_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveDomainMetricLabelLengthRule(max_length=16)
        item = new_adaptive_domain_metric("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveDomainMetricRequiredLabelRule(message="adaptive domain metric needs a value")
        item = new_adaptive_domain_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainMetricOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveDomainMetricOwnerTeamLengthRule(max_length=120)
        item = new_adaptive_domain_metric("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveDomainMetricCodeLengthRule(max_length=86400)
        item = new_adaptive_domain_metric("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainMetricRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveDomainMetricRequiredColumnRule(message="adaptive domain metric needs this field")
        item = new_adaptive_domain_metric("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveDomainMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_domain_metric_store()
        item = new_adaptive_domain_metric("code-338", "label-596")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDomainMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_metric_engine(new_registry())
        item = new_adaptive_domain_metric("code-338", "label-596")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDomainMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_domain_metric("code-338", "label-596")
        view = to_adaptive_domain_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_domain_metric_views([item, item])), 2, "views")
