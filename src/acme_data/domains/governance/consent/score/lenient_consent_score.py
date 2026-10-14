"""Lenient consent scores: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientConsentScoreStatus(StrEnum):
    """Where a lenient consent score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientConsentScore:
    """One lenient consent score, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    source: str
    column: str
    approved: bool
    quantity: int
    drift: float
    status: LenientConsentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentScoreStatus) -> bool:
        match self.status:
            case LenientConsentScoreStatus.IDLE:
                match next_:
                    case LenientConsentScoreStatus.READY | LenientConsentScoreStatus.STOPPED:
                        return True
                return False
            case LenientConsentScoreStatus.WARMING:
                return next_ == LenientConsentScoreStatus.DRAINING or next_ == LenientConsentScoreStatus.STOPPED
            case LenientConsentScoreStatus.READY:
                match next_:
                    case LenientConsentScoreStatus.DRAINING | LenientConsentScoreStatus.STOPPED:
                        return True
                return False
            case LenientConsentScoreStatus.DRAINING:
                match next_:
                    case LenientConsentScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConsentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient consent score'} {self.code}"

    def projected_value(self) -> float:
        return round(self.margin - self.drift, 2)

    def copy(self) -> LenientConsentScore:
        return LenientConsentScore(
            code=self.code,
            label=self.label,
            margin=self.margin,
            source=self.source,
            column=self.column,
            approved=self.approved,
            quantity=self.quantity,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_consent_score(code: str, label: str) -> LenientConsentScore:
    """Starts a lenient consent score in status idle."""
    return LenientConsentScore(
        code=code,
        label=label,
        margin=0.0,
        source="",
        column="",
        approved=False,
        quantity=0,
        drift=0.0,
        status=LenientConsentScoreStatus.IDLE,
    )


class LenientConsentScoreRule(Protocol):
    """A rule a lenient consent score must pass. Check returns its problems, or none."""

    def check(self, item: LenientConsentScore) -> list[str]: ...


@dataclass
class LenientConsentScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientConsentScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConsentScoreCodePrefixRule:
    prefix: str

    def check(self, item: LenientConsentScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientConsentScoreApprovedGuardRule:
    limit: float

    def check(self, item: LenientConsentScore) -> list[str]:
        if item.approved and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while approved"]
        return []


@dataclass
class LenientConsentScoreRequiredLabelRule:
    message: str

    def check(self, item: LenientConsentScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentScoreValidator:
    """Runs every rule of a lenient consent score."""

    rules: list[LenientConsentScoreRule]

    def validate(self, item: LenientConsentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientConsentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConsentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_consent_score_validator() -> LenientConsentScoreValidator:
    return LenientConsentScoreValidator(
        rules=[LenientConsentScoreDriftRangeRule(min=5.3, max=1115.7), LenientConsentScoreCodePrefixRule(prefix="OPS"), LenientConsentScoreApprovedGuardRule(limit=1.2), LenientConsentScoreRequiredLabelRule(message="lenient consent score needs an entry")],
    )


class LenientConsentScoreStore(Protocol):
    """Keeps lenient consent scores by code."""

    def find(self, code: str) -> LenientConsentScore | None: ...

    def save(self, item: LenientConsentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConsentScore]: ...


@dataclass
class MemoryLenientConsentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConsentScore]
    order: list[str]

    def find(self, code: str) -> LenientConsentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConsentScore) -> None:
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

    def list(self) -> list[LenientConsentScore]:
        out: list[LenientConsentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_consent_score_store() -> LenientConsentScoreStore:
    return MemoryLenientConsentScoreStore(items={}, order=[])


@dataclass
class CachedLenientConsentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConsentScoreStore
    entries: dict[str, LenientConsentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConsentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConsentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConsentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConsentScore]:
        return self.inner.list()


def new_cached_lenient_consent_score_store(
    inner: MemoryLenientConsentScoreStore,
    ttl: int,
    clock: Clock,
) -> LenientConsentScoreStore:
    return CachedLenientConsentScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConsentScoreQuery:
    """Selects lenient consent scores. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConsentScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConsentScore]) -> list[LenientConsentScore]:
        matched: list[LenientConsentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_consent_scores(
    store: LenientConsentScoreStore,
    query: LenientConsentScoreQuery,
) -> list[LenientConsentScore]:
    return query.apply(store.list())


class LenientConsentScoreAdjuster(Protocol):
    """One step of the lenient consent score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConsentScore, value: float) -> float: ...


@dataclass
class MinimumLenientConsentScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConsentScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientConsentScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientConsentScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientConsentScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientConsentScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientConsentScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientConsentScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientConsentScoreEngine:
    """Runs the lenient consent score steps in order and keeps a trace of each."""

    steps: list[LenientConsentScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientConsentScore) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConsentScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_consent_score_engine() -> LenientConsentScoreEngine:
    return LenientConsentScoreEngine(
        steps=[MinimumLenientConsentScoreAdjuster(minimum=45.6), CapLenientConsentScoreAdjuster(cap=44868.0), RoundingLenientConsentScoreAdjuster(step=0.25), TieredLenientConsentScoreAdjuster(bounds=[1877.0, 3728.0, 9394.0], rates=[1.08, 1.17, 1.17])],
        trace=[],
        floor=3.9,
        ceiling=22793.5,
    )


@dataclass
class LenientConsentScoreView:
    """How screens and exports show a lenient consent score."""

    code_text: str
    label_text: str
    margin_text: str
    source_text: str
    column: str
    approved: str
    quantity_text: str
    drift: str
    status_label: str


def to_lenient_consent_score_view(item: LenientConsentScore) -> LenientConsentScoreView:
    return LenientConsentScoreView(
        code_text=item.code,
        label_text=item.label,
        margin_text=format(item.margin, ".2f"),
        source_text=item.source,
        column=item.column,
        approved=f"{item.approved}",
        quantity_text=str(item.quantity),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_consent_score_views(items: list[LenientConsentScore]) -> list[LenientConsentScoreView]:
    views: list[LenientConsentScoreView] = []
    for item in items:
        views.append(to_lenient_consent_score_view(item))
    return views


def sum_lenient_consent_score_view(view: LenientConsentScoreView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_quantity = int(view.quantity_text)
    parsed_drift = float(view.drift)
    return parsed_margin + float(parsed_quantity) + parsed_drift


@dataclass
class LenientConsentScoreReport:
    """Totals of lenient consent scores by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_lenient_consent_score_report(
    title: str,
    items: list[LenientConsentScore],
    clock: Clock,
) -> LenientConsentScoreReport:
    groups: dict[str, list[LenientConsentScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConsentScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LenientConsentScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_consent_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_consent_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_lenient_consent_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-consent-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_consent_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46140.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46140.0:
            break
        spent += amount
        accepted += 1
    return accepted
