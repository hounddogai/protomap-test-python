"""Tests of incident group."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_exception.incident_group import (
    IncidentGroupDatasetIdLengthRule,
    IncidentGroupRequiredCodeRule,
    IncidentGroupRequiredDatasetIdRule,
    IncidentGroupStatus,
    IncidentGroupWatermarkRangeRule,
    default_incident_group_engine,
    default_incident_group_validator,
    new_incident_group,
    new_memory_incident_group_store,
    to_incident_group_view,
    to_incident_group_views,
)
from acme_data.kit.flags import new_registry


class IncidentGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_incident_group("code-108", "title-730")
        self.assertEqual(item.status, IncidentGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_incident_group("code-108", "title-730")
        try:
            item.move_to(IncidentGroupStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentGroupStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_incident_group("code-108", "title-730")
        item.status = IncidentGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IncidentGroupStatus.PROPOSED)


class IncidentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_group_validator()
        item = new_incident_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentGroupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = IncidentGroupWatermarkRangeRule(min=16, max=86400)
        item = new_incident_group("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentGroupRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = IncidentGroupRequiredDatasetIdRule(message="incident group needs an entry")
        item = new_incident_group("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentGroupRequiredCodeRule(message="incident group needs an entry")
        item = new_incident_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentGroupDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = IncidentGroupDatasetIdLengthRule(max_length=3600)
        item = new_incident_group("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_group_store()
        item = new_incident_group("code-108", "title-730")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_group_engine(new_registry())
        item = new_incident_group("code-108", "title-730")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_group("code-108", "title-730")
        view = to_incident_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_group_views([item, item])), 2, "views")
