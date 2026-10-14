"""Adaptive exposure bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveExposureBundleStatus(StrEnum):
    """Where a adaptive exposure bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveExposureBundle:
    """A adaptive exposure bundle as the exposure team keeps it."""

    code: str
    title: str
    score: float
    owner_team: str
    channel: str
    revision: int
    description: str
    status: AdaptiveExposureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureBundleStatus) -> bool:
        match self.status:
            case AdaptiveExposureBundleStatus.CREATED:
                return next_ == AdaptiveExposureBundleStatus.PUBLISHED or next_ == AdaptiveExposureBundleStatus.RETIRED
            case AdaptiveExposureBundleStatus.VALIDATED:
                match next_:
                    case AdaptiveExposureBundleStatus.RETIRED:
                        return True
                return False
            case AdaptiveExposureBundleStatus.PUBLISHED:
                return next_ == AdaptiveExposureBundleStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveExposureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(self.score * float(self.revision), 2)

    def copy(self) -> AdaptiveExposureBundle:
        return AdaptiveExposureBundle(
            code=self.code,
            title=self.title,
            score=self.score,
            owner_team=self.owner_team,
            channel=self.channel,
            revision=self.revision,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_exposure_bundle(code: str, title: str) -> AdaptiveExposureBundle:
    """Starts a adaptive exposure bundle in status created."""
    return AdaptiveExposureBundle(
        code=code,
        title=title,
        score=0.0,
        owner_team="",
        channel="",
        revision=0,
        description="",
        status=AdaptiveExposureBundleStatus.CREATED,
    )


class AdaptiveExposureBundleRule(Protocol):
    """A rule a adaptive exposure bundle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureBundle) -> list[str]: ...


@dataclass
class AdaptiveExposureBundleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureBundleAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class AdaptiveExposureBundleTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureBundleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureBundleCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExposureBundleRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveExposureBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureBundleValidator:
    """Runs every rule of a adaptive exposure bundle."""

    rules: list[AdaptiveExposureBundleRule]

    def validate(self, item: AdaptiveExposureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExposureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_bundle_validator() -> AdaptiveExposureBundleValidator:
    return AdaptiveExposureBundleValidator(
        rules=[AdaptiveExposureBundleOwnerTeamLengthRule(max_length=80), AdaptiveExposureBundleAllowedDescriptionRule(allowed=["manual", "weighted", "weighted"]), AdaptiveExposureBundleTitleLengthRule(max_length=1000), AdaptiveExposureBundleRequiredCodeRule(message="adaptive exposure bundle needs a value"), AdaptiveExposureBundleCodePrefixRule(prefix="ACM"), AdaptiveExposureBundleRequiredTitleRule(message="adaptive exposure bundle needs a value")],
    )


class AdaptiveExposureBundleStore(Protocol):
    """Keeps adaptive exposure bundles by code."""

    def find(self, code: str) -> AdaptiveExposureBundle | None: ...

    def save(self, item: AdaptiveExposureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExposureBundle]: ...


@dataclass
class MemoryAdaptiveExposureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExposureBundle]
    order: list[str]

    def find(self, code: str) -> AdaptiveExposureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExposureBundle) -> None:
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

    def list(self) -> list[AdaptiveExposureBundle]:
        out: list[AdaptiveExposureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_exposure_bundle_store() -> AdaptiveExposureBundleStore:
    return MemoryAdaptiveExposureBundleStore(items={}, order=[])


@dataclass
class CachedAdaptiveExposureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExposureBundleStore
    entries: dict[str, AdaptiveExposureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExposureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExposureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExposureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExposureBundle]:
        return self.inner.list()


def new_cached_adaptive_exposure_bundle_store(
    inner: MemoryAdaptiveExposureBundleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExposureBundleStore:
    return CachedAdaptiveExposureBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExposureBundleQuery:
    """Selects adaptive exposure bundles. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExposureBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExposureBundle]) -> list[AdaptiveExposureBundle]:
        matched: list[AdaptiveExposureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_exposure_bundles(
    store: AdaptiveExposureBundleStore,
    query: AdaptiveExposureBundleQuery,
) -> list[AdaptiveExposureBundle]:
    return query.apply(store.list())


class AdaptiveExposureBundleFactor(Protocol):
    """One step of the adaptive exposure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float: ...


@dataclass
class CapAdaptiveExposureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveExposureBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveExposureBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveExposureBundleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentAdaptiveExposureBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExposureBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExposureBundleEngine:
    """Runs the adaptive exposure bundle steps in order and keeps a trace of each."""

    steps: list[AdaptiveExposureBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExposureBundle) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExposureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_exposure_bundle_engine() -> AdaptiveExposureBundleEngine:
    return AdaptiveExposureBundleEngine(
        steps=[CapAdaptiveExposureBundleAdjuster(cap=34434.0), MinimumAdaptiveExposureBundleAdjuster(minimum=7.8), RoundingAdaptiveExposureBundleAdjuster(step=5.0), AdaptiveExposureBundleScoreOffsetAdjuster(weight=1.38), PercentAdaptiveExposureBundleAdjuster(percent=22.0)],
        trace=[],
        floor=3.0,
        ceiling=26890.2,
    )


@dataclass
class AdaptiveExposureBundleView:
    """How screens and exports show a adaptive exposure bundle."""

    code: str
    title: str
    score: str
    owner_team: str
    channel_text: str
    revision: str
    description_text: str
    status_label: str


def to_adaptive_exposure_bundle_view(item: AdaptiveExposureBundle) -> AdaptiveExposureBundleView:
    return AdaptiveExposureBundleView(
        code=truncate(item.code, 120),
        title=item.title,
        score=format(item.score, ".2f"),
        owner_team=item.owner_team,
        channel_text=truncate(item.channel, 80),
        revision=str(item.revision),
        description_text=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_exposure_bundle_views(items: list[AdaptiveExposureBundle]) -> list[AdaptiveExposureBundleView]:
    views: list[AdaptiveExposureBundleView] = []
    for item in items:
        views.append(to_adaptive_exposure_bundle_view(item))
    return views


def sum_adaptive_exposure_bundle_view(view: AdaptiveExposureBundleView) -> float:
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    return parsed_score + float(parsed_revision)


@dataclass
class AdaptiveExposureBundleReport:
    """Totals of adaptive exposure bundles by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_exposure_bundle_report(
    title: str,
    items: list[AdaptiveExposureBundle],
    clock: Clock,
) -> AdaptiveExposureBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveExposureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveExposureBundleManager:
    """Moves adaptive exposure bundles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExposureBundleStore
    validator: AdaptiveExposureBundleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExposureBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExposureBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExposureBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_adaptive_exposure_bundle_manager(
    store: AdaptiveExposureBundleStore,
    clock: Clock,
) -> AdaptiveExposureBundleManager:
    return AdaptiveExposureBundleManager(
        store=store,
        validator=default_adaptive_exposure_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_exposure_bundle_engine(),
    )


def adaptive_exposure_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_exposure_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-exposure-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_exposure_bundle_code(code: str) -> str:
    """Puts a adaptive exposure bundle code in its canonical AEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEB-"):
        return clean
    return f"AEB-{clean.replace(' ', '-')}"


def adaptive_exposure_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
