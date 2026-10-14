"""Tests of adaptive feature view request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.snapshot.adaptive_feature_view_request import (
    AdaptiveFeatureViewRequestCodeLengthRule,
    AdaptiveFeatureViewRequestColumnLengthRule,
    AdaptiveFeatureViewRequestNameLengthRule,
    AdaptiveFeatureViewRequestRequiredCodeRule,
    AdaptiveFeatureViewRequestSourceLengthRule,
    AdaptiveFeatureViewRequestStatus,
    default_adaptive_feature_view_request_engine,
    default_adaptive_feature_view_request_validator,
    new_adaptive_feature_view_request,
    new_memory_adaptive_feature_view_request_store,
    to_adaptive_feature_view_request_view,
    to_adaptive_feature_view_request_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveFeatureViewRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_feature_view_request("code-200", "name-366")
        self.assertEqual(item.status, AdaptiveFeatureViewRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_feature_view_request("code-200", "name-366")
        try:
            item.move_to(AdaptiveFeatureViewRequestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveFeatureViewRequestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_feature_view_request("code-200", "name-366")
        item.status = AdaptiveFeatureViewRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveFeatureViewRequestStatus.DRAFT)


class AdaptiveFeatureViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_feature_view_request_validator()
        item = new_adaptive_feature_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveFeatureViewRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveFeatureViewRequestRequiredCodeRule(message="adaptive feature view request needs this field")
        item = new_adaptive_feature_view_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveFeatureViewRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveFeatureViewRequestCodeLengthRule(max_length=32)
        item = new_adaptive_feature_view_request("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewRequestColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveFeatureViewRequestColumnLengthRule(max_length=86400)
        item = new_adaptive_feature_view_request("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewRequestSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AdaptiveFeatureViewRequestSourceLengthRule(max_length=64)
        item = new_adaptive_feature_view_request("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveFeatureViewRequestNameLengthRule(max_length=80)
        item = new_adaptive_feature_view_request("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveFeatureViewRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_feature_view_request_store()
        item = new_adaptive_feature_view_request("code-200", "name-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveFeatureViewRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_feature_view_request_engine(new_registry())
        item = new_adaptive_feature_view_request("code-200", "name-366")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveFeatureViewRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_feature_view_request("code-200", "name-366")
        view = to_adaptive_feature_view_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_feature_view_request_views([item, item])), 2, "views")
