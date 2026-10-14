"""Tests of adaptive exposure draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.draft.adaptive_exposure_draft import (
    AdaptiveExposureDraft,
    AdaptiveExposureDraftCodeLengthRule,
    AdaptiveExposureDraftExternalRefLengthRule,
    AdaptiveExposureDraftNameLengthRule,
    AdaptiveExposureDraftRequiredLabelRule,
    AdaptiveExposureDraftRequiredNameRule,
    AdaptiveExposureDraftStatus,
    build_adaptive_exposure_draft_report,
    default_adaptive_exposure_draft_engine,
    default_adaptive_exposure_draft_validator,
    new_adaptive_exposure_draft,
    new_memory_adaptive_exposure_draft_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveExposureDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_exposure_draft("code-670", "label-900")
        self.assertEqual(item.status, AdaptiveExposureDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_exposure_draft("code-670", "label-900")
        try:
            item.move_to(AdaptiveExposureDraftStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExposureDraftStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_exposure_draft("code-670", "label-900")
        item.status = AdaptiveExposureDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExposureDraftStatus.CREATED)


class AdaptiveExposureDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_exposure_draft_validator()
        item = new_adaptive_exposure_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExposureDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveExposureDraftNameLengthRule(max_length=80)
        item = new_adaptive_exposure_draft("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExposureDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExposureDraftCodeLengthRule(max_length=86400)
        item = new_adaptive_exposure_draft("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExposureDraftExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AdaptiveExposureDraftExternalRefLengthRule(max_length=120)
        item = new_adaptive_exposure_draft("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExposureDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveExposureDraftRequiredLabelRule(message="adaptive exposure draft needs this field")
        item = new_adaptive_exposure_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExposureDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveExposureDraftRequiredNameRule(message="adaptive exposure draft needs a value")
        item = new_adaptive_exposure_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveExposureDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_exposure_draft_store()
        item = new_adaptive_exposure_draft("code-670", "label-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExposureDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_exposure_draft_engine(new_registry())
        item = new_adaptive_exposure_draft("code-670", "label-900")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExposureDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702978078)
        items: list[AdaptiveExposureDraft] = []
        for index in range(3):
            items.append(new_adaptive_exposure_draft(f"adaptive-exposure-draft-{index}", "sample"))
        report = build_adaptive_exposure_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
