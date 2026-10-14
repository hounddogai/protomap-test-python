"""Primary consumer lag templates: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryConsumerLagTemplateStatus(StrEnum):
    """Where a primary consumer lag template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryConsumerLagTemplate:
    """A primary consumer lag template. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    revision: int
    description: str
    locale: str
    floor_value: float
    sample_rate: float
    maximum: float
    contact_email: str
    status: PrimaryConsumerLagTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagTemplateStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagTemplateStatus.OPEN:
                return next_ == PrimaryConsumerLagTemplateStatus.IN_REVIEW
            case PrimaryConsumerLagTemplateStatus.IN_REVIEW:
                match next_:
                    case PrimaryConsumerLagTemplateStatus.REOPENED:
                        return True
                return False
            case PrimaryConsumerLagTemplateStatus.RESOLVED:
                return next_ == PrimaryConsumerLagTemplateStatus.ARCHIVED
            case PrimaryConsumerLagTemplateStatus.REOPENED:
                match next_:
                    case PrimaryConsumerLagTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsumerLagTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.maximum * self.floor_value, 2)

    def copy(self) -> PrimaryConsumerLagTemplate:
        return PrimaryConsumerLagTemplate(
            code=self.code,
            label=self.label,
            column=self.column,
            revision=self.revision,
            description=self.description,
            locale=self.locale,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_consumer_lag_template(code: str, label: str) -> PrimaryConsumerLagTemplate:
    """Starts a primary consumer lag template in status open."""
    return PrimaryConsumerLagTemplate(
        code=code,
        label=label,
        column="",
        revision=0,
        description="",
        locale="",
        floor_value=0.0,
        sample_rate=0.0,
        maximum=0.0,
        contact_email="",
        status=PrimaryConsumerLagTemplateStatus.OPEN,
    )


class PrimaryConsumerLagTemplateRule(Protocol):
    """A rule a primary consumer lag template must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]: ...


@dataclass
class PrimaryConsumerLagTemplateAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class PrimaryConsumerLagTemplateCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryConsumerLagTemplateDescriptionLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsumerLagTemplateLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagTemplateRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagTemplateValidator:
    """Runs every rule of a primary consumer lag template."""

    rules: list[PrimaryConsumerLagTemplateRule]

    def validate(self, item: PrimaryConsumerLagTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsumerLagTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsumerLagTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consumer_lag_template_validator() -> PrimaryConsumerLagTemplateValidator:
    return PrimaryConsumerLagTemplateValidator(
        rules=[PrimaryConsumerLagTemplateAllowedContactEmailRule(allowed=["lenient", "seasonal", "scheduled"]), PrimaryConsumerLagTemplateCodePrefixRule(prefix="ACM"), PrimaryConsumerLagTemplateDescriptionLengthRule(max_length=1000), PrimaryConsumerLagTemplateFloorValueRangeRule(min=9.1, max=4451.9), PrimaryConsumerLagTemplateLabelLengthRule(max_length=64), PrimaryConsumerLagTemplateRequiredCodeRule(message="primary consumer lag template needs an entry")],
    )


class PrimaryConsumerLagTemplateStore(Protocol):
    """Keeps primary consumer lag templates by code."""

    def find(self, code: str) -> PrimaryConsumerLagTemplate | None: ...

    def save(self, item: PrimaryConsumerLagTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagTemplate]: ...


@dataclass
class MemoryPrimaryConsumerLagTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagTemplate) -> None:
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

    def list(self) -> list[PrimaryConsumerLagTemplate]:
        out: list[PrimaryConsumerLagTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_template_store() -> PrimaryConsumerLagTemplateStore:
    return MemoryPrimaryConsumerLagTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagTemplateStore
    entries: dict[str, PrimaryConsumerLagTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagTemplate]:
        return self.inner.list()


def new_cached_primary_consumer_lag_template_store(
    inner: MemoryPrimaryConsumerLagTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagTemplateStore:
    return CachedPrimaryConsumerLagTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagTemplateQuery:
    """Selects primary consumer lag templates. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagTemplate]) -> list[PrimaryConsumerLagTemplate]:
        matched: list[PrimaryConsumerLagTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_templates(
    store: PrimaryConsumerLagTemplateStore,
    query: PrimaryConsumerLagTemplateQuery,
) -> list[PrimaryConsumerLagTemplate]:
    return query.apply(store.list())


class PrimaryConsumerLagTemplateFactor(Protocol):
    """One step of the primary consumer lag template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsumerLagTemplate, value: float) -> float: ...


@dataclass
class PercentPrimaryConsumerLagTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConsumerLagTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryConsumerLagTemplateRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PrimaryConsumerLagTemplate, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumPrimaryConsumerLagTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConsumerLagTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryConsumerLagTemplateEngine:
    """Runs the primary consumer lag template steps in order and keeps a trace of each."""

    steps: list[PrimaryConsumerLagTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryConsumerLagTemplate) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryConsumerLagTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_consumer_lag_template_engine() -> PrimaryConsumerLagTemplateEngine:
    return PrimaryConsumerLagTemplateEngine(
        steps=[PercentPrimaryConsumerLagTemplateAdjuster(percent=21.9), PrimaryConsumerLagTemplateRevisionOffsetAdjuster(weight=0.71), MinimumPrimaryConsumerLagTemplateAdjuster(minimum=1.3)],
        trace=[],
        floor=0.5,
        ceiling=13547.3,
    )


@dataclass
class PrimaryConsumerLagTemplateView:
    """How screens and exports show a primary consumer lag template."""

    code: str
    label: str
    column: str
    revision_text: str
    description: str
    locale: str
    floor_value: str
    sample_rate: str
    maximum: str
    contact_email_text: str
    status_label: str


def to_primary_consumer_lag_template_view(item: PrimaryConsumerLagTemplate) -> PrimaryConsumerLagTemplateView:
    return PrimaryConsumerLagTemplateView(
        code=item.code,
        label=item.label,
        column=truncate(item.column, 120),
        revision_text=str(item.revision),
        description=item.description,
        locale=item.locale,
        floor_value=format(item.floor_value, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        maximum=format(item.maximum, ".2f"),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_primary_consumer_lag_template_views(
    items: list[PrimaryConsumerLagTemplate],
) -> list[PrimaryConsumerLagTemplateView]:
    views: list[PrimaryConsumerLagTemplateView] = []
    for item in items:
        views.append(to_primary_consumer_lag_template_view(item))
    return views


def sum_primary_consumer_lag_template_view(view: PrimaryConsumerLagTemplateView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_floor_value = float(view.floor_value)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_revision) + parsed_floor_value + parsed_sample_rate


def probe_primary_consumer_lag_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-consumer-lag-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_consumer_lag_template(score: float) -> str:
    """Names the band a primary consumer lag template score falls in."""
    if score < 31.3:
        return "ok"
    if score < 60.6:
        return "minimal"
    if score < 97.7:
        return "critical"
    return "elevated"
