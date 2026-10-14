"""Legacy connector templates: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyConnectorTemplateStatus(StrEnum):
    """Where a legacy connector template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyConnectorTemplate:
    """A legacy connector template. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    checksum: str
    channel: str
    version: int
    active: bool
    capacity: int
    status: LegacyConnectorTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConnectorTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyConnectorTemplateStatus) -> bool:
        match self.status:
            case LegacyConnectorTemplateStatus.NEW:
                return next_ == LegacyConnectorTemplateStatus.FAILED
            case LegacyConnectorTemplateStatus.QUEUED:
                return next_ == LegacyConnectorTemplateStatus.FAILED
            case LegacyConnectorTemplateStatus.RUNNING:
                match next_:
                    case LegacyConnectorTemplateStatus.FAILED:
                        return True
                return False
            case LegacyConnectorTemplateStatus.DONE:
                match next_:
                    case LegacyConnectorTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConnectorTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy connector template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) + float(self.version), 2)

    def copy(self) -> LegacyConnectorTemplate:
        return LegacyConnectorTemplate(
            code=self.code,
            label=self.label,
            score=self.score,
            checksum=self.checksum,
            channel=self.channel,
            version=self.version,
            active=self.active,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_connector_template(code: str, label: str) -> LegacyConnectorTemplate:
    """Starts a legacy connector template in status new."""
    return LegacyConnectorTemplate(
        code=code,
        label=label,
        score=0.0,
        checksum="",
        channel="",
        version=0,
        active=False,
        capacity=0,
        status=LegacyConnectorTemplateStatus.NEW,
    )


class LegacyConnectorTemplateRule(Protocol):
    """A rule a legacy connector template must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConnectorTemplate) -> list[str]: ...


@dataclass
class LegacyConnectorTemplateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConnectorTemplate) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConnectorTemplateRequiredChecksumRule:
    message: str

    def check(self, item: LegacyConnectorTemplate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConnectorTemplateAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: LegacyConnectorTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is blocked"]
        return []


@dataclass
class LegacyConnectorTemplateChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyConnectorTemplate) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConnectorTemplateValidator:
    """Runs every rule of a legacy connector template."""

    rules: list[LegacyConnectorTemplateRule]

    def validate(self, item: LegacyConnectorTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConnectorTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConnectorTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_connector_template_validator() -> LegacyConnectorTemplateValidator:
    return LegacyConnectorTemplateValidator(
        rules=[LegacyConnectorTemplateCapacityRangeRule(min=64, max=3600), LegacyConnectorTemplateRequiredChecksumRule(message="legacy connector template needs a value"), LegacyConnectorTemplateAllowedChecksumRule(allowed=["rolling", "pending"]), LegacyConnectorTemplateChecksumLengthRule(max_length=80)],
    )


class LegacyConnectorTemplateStore(Protocol):
    """Keeps legacy connector templates by code."""

    def find(self, code: str) -> LegacyConnectorTemplate | None: ...

    def save(self, item: LegacyConnectorTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConnectorTemplate]: ...


@dataclass
class MemoryLegacyConnectorTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConnectorTemplate]
    order: list[str]

    def find(self, code: str) -> LegacyConnectorTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConnectorTemplate) -> None:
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

    def list(self) -> list[LegacyConnectorTemplate]:
        out: list[LegacyConnectorTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_connector_template_store() -> LegacyConnectorTemplateStore:
    return MemoryLegacyConnectorTemplateStore(items={}, order=[])


@dataclass
class CachedLegacyConnectorTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConnectorTemplateStore
    entries: dict[str, LegacyConnectorTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConnectorTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConnectorTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConnectorTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConnectorTemplate]:
        return self.inner.list()


def new_cached_legacy_connector_template_store(
    inner: MemoryLegacyConnectorTemplateStore,
    ttl: int,
    clock: Clock,
) -> LegacyConnectorTemplateStore:
    return CachedLegacyConnectorTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConnectorTemplateQuery:
    """Selects legacy connector templates. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConnectorTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConnectorTemplate]) -> list[LegacyConnectorTemplate]:
        matched: list[LegacyConnectorTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_connector_templates(
    store: LegacyConnectorTemplateStore,
    query: LegacyConnectorTemplateQuery,
) -> list[LegacyConnectorTemplate]:
    return query.apply(store.list())


class LegacyConnectorTemplateAdjuster(Protocol):
    """One step of the legacy connector template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float: ...


@dataclass
class FlaggedLegacyConnectorTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelLegacyConnectorTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyConnectorTemplateVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PercentLegacyConnectorTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyConnectorTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyConnectorTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyConnectorTemplateEngine:
    """Runs the legacy connector template steps in order and keeps a trace of each."""

    steps: list[LegacyConnectorTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyConnectorTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConnectorTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_connector_template_engine(flags: Registry) -> LegacyConnectorTemplateEngine:
    return LegacyConnectorTemplateEngine(
        steps=[FlaggedLegacyConnectorTemplateAdjuster(flags=flags, flag="legacy-connector-template-seasonal", percent=9.4), ChannelLegacyConnectorTemplateAdjuster(factors={"west": 1.3}), LegacyConnectorTemplateVersionOffsetAdjuster(weight=1.18), PercentLegacyConnectorTemplateAdjuster(percent=-20.3), TieredLegacyConnectorTemplateAdjuster(bounds=[4454.0, 5342.0, 6799.0, 7937.0], rates=[1.13, 0.96, 0.86, 1.15])],
        trace=[],
        floor=1.2,
        ceiling=39109.1,
    )


@dataclass
class LegacyConnectorTemplateReport:
    """Totals of legacy connector templates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_legacy_connector_template_report(
    title: str,
    items: list[LegacyConnectorTemplate],
    clock: Clock,
) -> LegacyConnectorTemplateReport:
    groups: dict[str, list[LegacyConnectorTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyConnectorTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LegacyConnectorTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_connector_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_legacy_connector_template_code(code: str) -> str:
    """Puts a legacy connector template code in its canonical LCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCT-"):
        return clean
    return f"LCT-{clean.replace(' ', '-')}"
