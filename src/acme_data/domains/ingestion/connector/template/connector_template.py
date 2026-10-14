"""Connector templates: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_override.default_throttle_override import (
    DefaultThrottleOverride,
    normalize_default_throttle_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConnectorTemplateStatus(StrEnum):
    """Where a connector template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConnectorTemplate:
    """A connector template. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    freshness_hours: int
    bytes_scanned: int
    drift: float
    region: str
    dataset_id: str
    floor_value: float
    visible: bool
    window_days: int
    status: ConnectorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorTemplateStatus) -> bool:
        match self.status:
            case ConnectorTemplateStatus.CREATED:
                match next_:
                    case ConnectorTemplateStatus.PUBLISHED:
                        return True
                return False
            case ConnectorTemplateStatus.VALIDATED:
                return next_ == ConnectorTemplateStatus.RETIRED
            case ConnectorTemplateStatus.PUBLISHED:
                match next_:
                    case ConnectorTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.drift * float(self.window_days), 2)

    def copy(self) -> ConnectorTemplate:
        return ConnectorTemplate(
            code=self.code,
            label=self.label,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            region=self.region,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            visible=self.visible,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_connector_template(code: str, label: str) -> ConnectorTemplate:
    """Starts a connector template in status created."""
    return ConnectorTemplate(
        code=code,
        label=label,
        discount=0.0,
        freshness_hours=0,
        bytes_scanned=0,
        drift=0.0,
        region="",
        dataset_id="",
        floor_value=0.0,
        visible=False,
        window_days=0,
        status=ConnectorTemplateStatus.CREATED,
    )


class ConnectorTemplateRule(Protocol):
    """A rule a connector template must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorTemplate) -> list[str]: ...


@dataclass
class ConnectorTemplateRegionLengthRule:
    max_length: int

    def check(self, item: ConnectorTemplate) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTemplateLabelLengthRule:
    max_length: int

    def check(self, item: ConnectorTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTemplateDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorTemplate) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ConnectorTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTemplateValidator:
    """Runs every rule of a connector template."""

    rules: list[ConnectorTemplateRule]

    def validate(self, item: ConnectorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_template_validator() -> ConnectorTemplateValidator:
    return ConnectorTemplateValidator(
        rules=[ConnectorTemplateRegionLengthRule(max_length=120), ConnectorTemplateLabelLengthRule(max_length=16), ConnectorTemplateDiscountRangeRule(min=5.0, max=3424.4), ConnectorTemplateCodeLengthRule(max_length=1000)],
    )


class ConnectorTemplateStore(Protocol):
    """Keeps connector templates by code."""

    def find(self, code: str) -> ConnectorTemplate | None: ...

    def save(self, item: ConnectorTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorTemplate]: ...


@dataclass
class MemoryConnectorTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorTemplate]
    order: list[str]

    def find(self, code: str) -> ConnectorTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorTemplate) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ConnectorTemplate]:
        out: list[ConnectorTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_template_store() -> ConnectorTemplateStore:
    return MemoryConnectorTemplateStore(items={}, order=[])


@dataclass
class CachedConnectorTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorTemplateStore
    entries: dict[str, ConnectorTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorTemplate]:
        return self.inner.list()


def new_cached_connector_template_store(
    inner: MemoryConnectorTemplateStore,
    ttl: int,
    clock: Clock,
) -> ConnectorTemplateStore:
    return CachedConnectorTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorTemplateQuery:
    """Selects connector templates. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorTemplate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorTemplate]) -> list[ConnectorTemplate]:
        matched: list[ConnectorTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_templates(
    store: ConnectorTemplateStore,
    query: ConnectorTemplateQuery,
) -> list[ConnectorTemplate]:
    return query.apply(store.list())


class ConnectorTemplateFactor(Protocol):
    """One step of the connector template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorTemplate, value: float) -> float: ...


@dataclass
class RoundingConnectorTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConnectorTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConnectorTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionConnectorTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConnectorTemplateFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ConnectorTemplate, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ConnectorTemplateEngine:
    """Runs the connector template steps in order and keeps a trace of each."""

    steps: list[ConnectorTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorTemplate) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_template_engine(flags: Registry) -> ConnectorTemplateEngine:
    return ConnectorTemplateEngine(
        steps=[RoundingConnectorTemplateAdjuster(step=0.05), FlaggedConnectorTemplateAdjuster(flags=flags, flag="connector-template-capped", percent=-3.2), MinimumConnectorTemplateAdjuster(minimum=26.1), TieredConnectorTemplateAdjuster(bounds=[1042.0, 5352.0, 6881.0, 8098.0], rates=[1.03, 1.18, 1.12, 0.8]), RegionConnectorTemplateAdjuster(factors={"north": 1.27, "south": 1.36}), ConnectorTemplateFloorValueOffsetAdjuster(weight=1.14)],
        trace=[],
        floor=3.3,
        ceiling=12482.2,
    )


@dataclass
class ConnectorTemplateView:
    """How screens and exports show a connector template."""

    code: str
    label_text: str
    discount: str
    freshness_hours_text: str
    bytes_scanned: str
    drift: str
    region: str
    dataset_id: str
    floor_value: str
    visible_text: str
    window_days: str
    status_label: str


def to_connector_template_view(item: ConnectorTemplate) -> ConnectorTemplateView:
    return ConnectorTemplateView(
        code=item.code,
        label_text=item.label,
        discount=format(item.discount, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        bytes_scanned=str(item.bytes_scanned),
        drift=format(item.drift, ".2f"),
        region=item.region,
        dataset_id=truncate(item.dataset_id, 80),
        floor_value=format(item.floor_value, ".2f"),
        visible_text=f"{item.visible}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_connector_template_views(items: list[ConnectorTemplate]) -> list[ConnectorTemplateView]:
    views: list[ConnectorTemplateView] = []
    for item in items:
        views.append(to_connector_template_view(item))
    return views


def sum_connector_template_view(view: ConnectorTemplateView) -> float:
    parsed_discount = float(view.discount)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_discount + float(parsed_freshness_hours) + float(parsed_bytes_scanned)


def normalize_connector_template_code(code: str) -> str:
    """Puts a connector template code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"


def connector_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def connector_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58001.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58001.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_throttle_overrides_for_template(items: list[DefaultThrottleOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_connector_templates_from_override(items: list[DefaultThrottleOverride]) -> list[ConnectorTemplate]:
    out: list[ConnectorTemplate] = []
    for item in items:
        derived = new_connector_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_connector_template(item: ConnectorTemplate) -> str:
    return normalize_default_throttle_override_code(item.code)
