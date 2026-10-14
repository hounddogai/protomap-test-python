"""Shadow overrides: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowOverrideStatus(StrEnum):
    """Where a shadow override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowOverride:
    """A shadow override. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    batch_size: int
    updated_at: int
    country: str
    quantity: int
    score: float
    status: ShadowOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowOverrideStatus) -> bool:
        match self.status:
            case ShadowOverrideStatus.PROPOSED:
                return next_ == ShadowOverrideStatus.APPROVED
            case ShadowOverrideStatus.APPROVED:
                return next_ == ShadowOverrideStatus.WITHDRAWN
            case ShadowOverrideStatus.REJECTED:
                match next_:
                    case ShadowOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.score * float(self.quantity), 2)

    def copy(self) -> ShadowOverride:
        return ShadowOverride(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            country=self.country,
            quantity=self.quantity,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_shadow_override(code: str, label: str) -> ShadowOverride:
    """Starts a shadow override in status proposed."""
    return ShadowOverride(
        code=code,
        label=label,
        job_id="",
        batch_size=0,
        updated_at=0,
        country="",
        quantity=0,
        score=0.0,
        status=ShadowOverrideStatus.PROPOSED,
    )


class ShadowOverrideRule(Protocol):
    """A rule a shadow override must pass. Check returns its problems, or none."""

    def check(self, item: ShadowOverride) -> list[str]: ...


@dataclass
class ShadowOverrideRequiredCountryRule:
    message: str

    def check(self, item: ShadowOverride) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: ShadowOverride) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowOverrideBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ShadowOverride) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ShadowOverrideRequiredCodeRule:
    message: str

    def check(self, item: ShadowOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ShadowOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ShadowOverrideValidator:
    """Runs every rule of a shadow override."""

    rules: list[ShadowOverrideRule]

    def validate(self, item: ShadowOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_override_validator() -> ShadowOverrideValidator:
    return ShadowOverrideValidator(
        rules=[ShadowOverrideRequiredCountryRule(message="shadow override needs an entry"), ShadowOverrideScoreRangeRule(min=6.2, max=2563.4), ShadowOverrideBatchSizeRangeRule(min=255, max=1000), ShadowOverrideRequiredCodeRule(message="shadow override needs a value"), ShadowOverrideAllowedCodeRule(allowed=["regional", "lenient", "manual"])],
    )


class ShadowOverrideStore(Protocol):
    """Keeps shadow overrides by code."""

    def find(self, code: str) -> ShadowOverride | None: ...

    def save(self, item: ShadowOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowOverride]: ...


@dataclass
class MemoryShadowOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowOverride]
    order: list[str]

    def find(self, code: str) -> ShadowOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowOverride) -> None:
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

    def list(self) -> list[ShadowOverride]:
        out: list[ShadowOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_override_store() -> ShadowOverrideStore:
    return MemoryShadowOverrideStore(items={}, order=[])


@dataclass
class CachedShadowOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowOverrideStore
    entries: dict[str, ShadowOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowOverride]:
        return self.inner.list()


def new_cached_shadow_override_store(
    inner: MemoryShadowOverrideStore,
    ttl: int,
    clock: Clock,
) -> ShadowOverrideStore:
    return CachedShadowOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowOverrideQuery:
    """Selects shadow overrides. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowOverride]) -> list[ShadowOverride]:
        matched: list[ShadowOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_overrides(store: ShadowOverrideStore, query: ShadowOverrideQuery) -> list[ShadowOverride]:
    return query.apply(store.list())


class ShadowOverrideAdjuster(Protocol):
    """One step of the shadow override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowOverride, value: float) -> float: ...


@dataclass
class FlaggedShadowOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapShadowOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingShadowOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryShadowOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ShadowOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ShadowOverrideEngine:
    """Runs the shadow override steps in order and keeps a trace of each."""

    steps: list[ShadowOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowOverride) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_override_engine(flags: Registry) -> ShadowOverrideEngine:
    return ShadowOverrideEngine(
        steps=[FlaggedShadowOverrideAdjuster(flags=flags, flag="shadow-override-pending", percent=4.2), CapShadowOverrideAdjuster(cap=41357.0), RoundingShadowOverrideAdjuster(step=5.0), CountryShadowOverrideAdjuster(factors={"west": 1.09, "online": 0.79, "north": 1.13})],
        trace=[],
        floor=1.6,
        ceiling=69873.1,
    )


@dataclass
class ShadowOverrideView:
    """How screens and exports show a shadow override."""

    code_text: str
    label: str
    job_id_text: str
    batch_size_text: str
    updated_at: str
    country: str
    quantity: str
    score_text: str
    status_label: str


def to_shadow_override_view(item: ShadowOverride) -> ShadowOverrideView:
    return ShadowOverrideView(
        code_text=item.code,
        label=truncate(item.label, 120),
        job_id_text=item.job_id,
        batch_size_text=str(item.batch_size),
        updated_at=str(item.updated_at),
        country=item.country,
        quantity=str(item.quantity),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_override_views(items: list[ShadowOverride]) -> list[ShadowOverrideView]:
    views: list[ShadowOverrideView] = []
    for item in items:
        views.append(to_shadow_override_view(item))
    return views


def sum_shadow_override_view(view: ShadowOverrideView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_updated_at = int(view.updated_at)
    parsed_quantity = int(view.quantity)
    return float(parsed_batch_size) + float(parsed_updated_at) + float(parsed_quantity)


@dataclass
class ShadowOverrideReport:
    """Totals of shadow overrides by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_shadow_override_report(title: str, items: list[ShadowOverride], clock: Clock) -> ShadowOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ShadowOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowOverrideCoordinator:
    """Moves shadow overrides through their life cycle and keeps a journal of what it did."""

    store: ShadowOverrideStore
    validator: ShadowOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ShadowOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_override_coordinator(
    store: ShadowOverrideStore,
    clock: Clock,
    flags: Registry,
) -> ShadowOverrideCoordinator:
    return ShadowOverrideCoordinator(
        store=store,
        validator=default_shadow_override_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_override_engine(flags),
    )


def shadow_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_shadow_override(score: float) -> str:
    """Names the band a shadow override score falls in."""
    if score < 11.3:
        return "minimal"
    if score < 53.0:
        return "watch"
    if score < 73.1:
        return "low"
    if score < 76.4:
        return "critical"
    return "elevated"
