"""Capped view bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedViewBundleStatus(StrEnum):
    """Where a capped view bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedViewBundle:
    """A capped view bundle as the view team keeps it."""

    code: str
    name: str
    null_ratio: float
    title: str
    schema_version: int
    score: float
    minimum: float
    status: CappedViewBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedViewBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedViewBundleStatus) -> bool:
        match self.status:
            case CappedViewBundleStatus.REQUESTED:
                match next_:
                    case CappedViewBundleStatus.GRANTED | CappedViewBundleStatus.EXPIRED:
                        return True
                return False
            case CappedViewBundleStatus.GRANTED:
                match next_:
                    case CappedViewBundleStatus.REVOKED | CappedViewBundleStatus.EXPIRED:
                        return True
                return False
            case CappedViewBundleStatus.REVOKED:
                match next_:
                    case CappedViewBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedViewBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped view bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.schema_version) + self.null_ratio, 2)

    def copy(self) -> CappedViewBundle:
        return CappedViewBundle(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            title=self.title,
            schema_version=self.schema_version,
            score=self.score,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_view_bundle(code: str, name: str) -> CappedViewBundle:
    """Starts a capped view bundle in status requested."""
    return CappedViewBundle(
        code=code,
        name=name,
        null_ratio=0.0,
        title="",
        schema_version=0,
        score=0.0,
        minimum=0.0,
        status=CappedViewBundleStatus.REQUESTED,
    )


class CappedViewBundleRule(Protocol):
    """A rule a capped view bundle must pass. Check returns its problems, or none."""

    def check(self, item: CappedViewBundle) -> list[str]: ...


@dataclass
class CappedViewBundleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedViewBundle) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CappedViewBundleCodeLengthRule:
    max_length: int

    def check(self, item: CappedViewBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedViewBundleCodePrefixRule:
    prefix: str

    def check(self, item: CappedViewBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedViewBundleValidator:
    """Runs every rule of a capped view bundle."""

    rules: list[CappedViewBundleRule]

    def validate(self, item: CappedViewBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedViewBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedViewBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_view_bundle_validator() -> CappedViewBundleValidator:
    return CappedViewBundleValidator(
        rules=[CappedViewBundleMinimumRangeRule(min=3.3, max=1270.4), CappedViewBundleCodeLengthRule(max_length=1000), CappedViewBundleCodePrefixRule(prefix="Q")],
    )


class CappedViewBundleStore(Protocol):
    """Keeps capped view bundles by code."""

    def find(self, code: str) -> CappedViewBundle | None: ...

    def save(self, item: CappedViewBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedViewBundle]: ...


@dataclass
class MemoryCappedViewBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedViewBundle]
    order: list[str]

    def find(self, code: str) -> CappedViewBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedViewBundle) -> None:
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

    def list(self) -> list[CappedViewBundle]:
        out: list[CappedViewBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_view_bundle_store() -> CappedViewBundleStore:
    return MemoryCappedViewBundleStore(items={}, order=[])


@dataclass
class CachedCappedViewBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedViewBundleStore
    entries: dict[str, CappedViewBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedViewBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedViewBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedViewBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedViewBundle]:
        return self.inner.list()


def new_cached_capped_view_bundle_store(
    inner: MemoryCappedViewBundleStore,
    ttl: int,
    clock: Clock,
) -> CappedViewBundleStore:
    return CachedCappedViewBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedViewBundleQuery:
    """Selects capped view bundles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedViewBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedViewBundle]) -> list[CappedViewBundle]:
        matched: list[CappedViewBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_view_bundles(store: CappedViewBundleStore, query: CappedViewBundleQuery) -> list[CappedViewBundle]:
    return query.apply(store.list())


class CappedViewBundleFactor(Protocol):
    """One step of the capped view bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedViewBundle, value: float) -> float: ...


@dataclass
class TieredCappedViewBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedViewBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameCappedViewBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedViewBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedViewBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedViewBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedViewBundleEngine:
    """Runs the capped view bundle steps in order and keeps a trace of each."""

    steps: list[CappedViewBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedViewBundle) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[CappedViewBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_view_bundle_engine() -> CappedViewBundleEngine:
    return CappedViewBundleEngine(
        steps=[TieredCappedViewBundleAdjuster(bounds=[7713.0, 8764.0], rates=[1.09, 1.09]), NameCappedViewBundleAdjuster(factors={"east": 1.07, "south": 0.83, "west": 0.89}), CapCappedViewBundleAdjuster(cap=14262.0)],
        trace=[],
        floor=3.6,
        ceiling=93942.0,
    )


@dataclass
class CappedViewBundleView:
    """How screens and exports show a capped view bundle."""

    code: str
    name: str
    null_ratio: str
    title: str
    schema_version: str
    score_text: str
    minimum_text: str
    status_label: str


def to_capped_view_bundle_view(item: CappedViewBundle) -> CappedViewBundleView:
    return CappedViewBundleView(
        code=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        title=truncate(item.title, 120),
        schema_version=str(item.schema_version),
        score_text=format(item.score, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_view_bundle_views(items: list[CappedViewBundle]) -> list[CappedViewBundleView]:
    views: list[CappedViewBundleView] = []
    for item in items:
        views.append(to_capped_view_bundle_view(item))
    return views


def sum_capped_view_bundle_view(view: CappedViewBundleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_schema_version = int(view.schema_version)
    parsed_score = float(view.score_text)
    return parsed_null_ratio + float(parsed_schema_version) + parsed_score


@dataclass
class CappedViewBundleReport:
    """Totals of capped view bundles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_view_bundle_report(
    title: str,
    items: list[CappedViewBundle],
    clock: Clock,
) -> CappedViewBundleReport:
    groups: dict[str, list[CappedViewBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedViewBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return CappedViewBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedViewBundleService:
    """Moves capped view bundles through their life cycle and keeps a journal of what it did."""

    store: CappedViewBundleStore
    validator: CappedViewBundleValidator
    clock: Clock
    journal: list[str]
    engine: CappedViewBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedViewBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedViewBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view bundle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_view_bundle_service(store: CappedViewBundleStore, clock: Clock) -> CappedViewBundleService:
    return CappedViewBundleService(
        store=store,
        validator=default_capped_view_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_view_bundle_engine(),
    )


def merge_capped_view_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_view_bundle(score: float) -> str:
    """Names the band a capped view bundle score falls in."""
    if score < 21.5:
        return "minimal"
    if score < 31.3:
        return "watch"
    if score < 98.2:
        return "ok"
    return "elevated"
