"""Purpose thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeThresholdStatus(StrEnum):
    """Where a purpose threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeThreshold:
    """A purpose threshold as the purpose team keeps it."""

    code: str
    title: str
    visible: bool
    updated_at: int
    freshness_hours: int
    revision: int
    sample_rate: float
    tags: list[str]
    notes: str
    bytes_scanned: int
    checksum: str
    status: PurposeThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeThresholdStatus) -> bool:
        match self.status:
            case PurposeThresholdStatus.REQUESTED:
                return next_ == PurposeThresholdStatus.REVOKED
            case PurposeThresholdStatus.GRANTED:
                match next_:
                    case PurposeThresholdStatus.EXPIRED:
                        return True
                return False
            case PurposeThresholdStatus.REVOKED:
                return next_ == PurposeThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: PurposeThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) + float(self.bytes_scanned), 2)

    def copy(self) -> PurposeThreshold:
        return PurposeThreshold(
            code=self.code,
            title=self.title,
            visible=self.visible,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            revision=self.revision,
            sample_rate=self.sample_rate,
            tags=self.tags,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_threshold(code: str, title: str) -> PurposeThreshold:
    """Starts a purpose threshold in status requested."""
    return PurposeThreshold(
        code=code,
        title=title,
        visible=False,
        updated_at=0,
        freshness_hours=0,
        revision=0,
        sample_rate=0.0,
        tags=[],
        notes="",
        bytes_scanned=0,
        checksum="",
        status=PurposeThresholdStatus.REQUESTED,
    )


class PurposeThresholdRule(Protocol):
    """A rule a purpose threshold must pass. Check returns its problems, or none."""

    def check(self, item: PurposeThreshold) -> list[str]: ...


@dataclass
class PurposeThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PurposeThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class PurposeThresholdRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PurposeThreshold) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PurposeThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PurposeThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PurposeThresholdFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PurposeThreshold) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PurposeThresholdRequiredTitleRule:
    message: str

    def check(self, item: PurposeThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeThresholdRequiredNotesRule:
    message: str

    def check(self, item: PurposeThreshold) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeThresholdValidator:
    """Runs every rule of a purpose threshold."""

    rules: list[PurposeThresholdRule]

    def validate(self, item: PurposeThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_threshold_validator() -> PurposeThresholdValidator:
    return PurposeThresholdValidator(
        rules=[PurposeThresholdAllowedCodeRule(allowed=["scheduled", "primary"]), PurposeThresholdRevisionRangeRule(min=16, max=3600), PurposeThresholdTagsLimitRule(max_count=64, banned=["pending", "batched"]), PurposeThresholdFreshnessHoursRangeRule(min=32, max=3600), PurposeThresholdRequiredTitleRule(message="purpose threshold needs a value"), PurposeThresholdRequiredNotesRule(message="purpose threshold needs a value")],
    )


class PurposeThresholdStore(Protocol):
    """Keeps purpose thresholds by code."""

    def find(self, code: str) -> PurposeThreshold | None: ...

    def save(self, item: PurposeThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeThreshold]: ...


@dataclass
class MemoryPurposeThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeThreshold]
    order: list[str]

    def find(self, code: str) -> PurposeThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeThreshold) -> None:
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

    def list(self) -> list[PurposeThreshold]:
        out: list[PurposeThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_threshold_store() -> PurposeThresholdStore:
    return MemoryPurposeThresholdStore(items={}, order=[])


@dataclass
class CachedPurposeThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeThresholdStore
    entries: dict[str, PurposeThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeThreshold]:
        return self.inner.list()


def new_cached_purpose_threshold_store(
    inner: MemoryPurposeThresholdStore,
    ttl: int,
    clock: Clock,
) -> PurposeThresholdStore:
    return CachedPurposeThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeThresholdQuery:
    """Selects purpose thresholds. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeThreshold]) -> list[PurposeThreshold]:
        matched: list[PurposeThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_thresholds(store: PurposeThresholdStore, query: PurposeThresholdQuery) -> list[PurposeThreshold]:
    return query.apply(store.list())


class PurposeThresholdModifier(Protocol):
    """One step of the purpose threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeThreshold, value: float) -> float: ...


@dataclass
class FlaggedPurposeThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeThresholdFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: PurposeThreshold, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class CapPurposeThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPurposeThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPurposeThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeThresholdEngine:
    """Runs the purpose threshold steps in order and keeps a trace of each."""

    steps: list[PurposeThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeThreshold) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PurposeThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_threshold_engine(flags: Registry) -> PurposeThresholdEngine:
    return PurposeThresholdEngine(
        steps=[FlaggedPurposeThresholdAdjuster(flags=flags, flag="purpose-threshold-strict", percent=6.3), PurposeThresholdFreshnessHoursOffsetAdjuster(weight=1.41), CapPurposeThresholdAdjuster(cap=4633.0), TieredPurposeThresholdAdjuster(bounds=[3011.0, 6903.0, 8570.0, 9894.0], rates=[1.09, 0.88, 1.06, 0.94]), RoundingPurposeThresholdAdjuster(step=0.1)],
        trace=[],
        floor=0.7,
        ceiling=67049.4,
    )


@dataclass
class PurposeThresholdView:
    """How screens and exports show a purpose threshold."""

    code_text: str
    title: str
    visible: str
    updated_at: str
    freshness_hours_text: str
    revision: str
    sample_rate: str
    notes_text: str
    bytes_scanned_text: str
    checksum: str
    status_label: str


def to_purpose_threshold_view(item: PurposeThreshold) -> PurposeThresholdView:
    return PurposeThresholdView(
        code_text=truncate(item.code, 40),
        title=truncate(item.title, 80),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        freshness_hours_text=str(item.freshness_hours),
        revision=str(item.revision),
        sample_rate=format(item.sample_rate, ".2f"),
        notes_text=item.notes,
        bytes_scanned_text=str(item.bytes_scanned),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_threshold_views(items: list[PurposeThreshold]) -> list[PurposeThresholdView]:
    views: list[PurposeThresholdView] = []
    for item in items:
        views.append(to_purpose_threshold_view(item))
    return views


def sum_purpose_threshold_view(view: PurposeThresholdView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_revision = int(view.revision)
    return float(parsed_updated_at) + float(parsed_freshness_hours) + float(parsed_revision)


@dataclass
class PurposeThresholdReport:
    """Totals of purpose thresholds by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_purpose_threshold_report(
    title: str,
    items: list[PurposeThreshold],
    clock: Clock,
) -> PurposeThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return PurposeThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeThresholdCoordinator:
    """Moves purpose thresholds through their life cycle and keeps a journal of what it did."""

    store: PurposeThresholdStore
    validator: PurposeThresholdValidator
    clock: Clock
    journal: list[str]
    engine: PurposeThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_purpose_threshold_coordinator(
    store: PurposeThresholdStore,
    clock: Clock,
    flags: Registry,
) -> PurposeThresholdCoordinator:
    return PurposeThresholdCoordinator(
        store=store,
        validator=default_purpose_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_threshold_engine(flags),
    )


def classify_purpose_threshold(score: float) -> str:
    """Names the band a purpose threshold score falls in."""
    if score < 57.0:
        return "elevated"
    if score < 62.1:
        return "low"
    if score < 93.2:
        return "high"
    if score < 99.6:
        return "ok"
    return "medium"


def purpose_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15456.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15456.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_purpose_threshold_code(code: str) -> str:
    """Puts a purpose threshold code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"
