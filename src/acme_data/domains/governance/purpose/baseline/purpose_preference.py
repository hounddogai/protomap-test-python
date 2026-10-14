"""Purpose preferences: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposePreferenceStatus(StrEnum):
    """Where a purpose preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposePreference:
    """One purpose preference, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    unit: str
    score: float
    watermark: int
    model_id: str
    attributes: dict[str, str]
    contact_email: str
    duration_minutes: int
    status: PurposePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposePreferenceStatus) -> bool:
        match self.status:
            case PurposePreferenceStatus.OPEN:
                match next_:
                    case PurposePreferenceStatus.REOPENED:
                        return True
                return False
            case PurposePreferenceStatus.IN_REVIEW:
                return next_ == PurposePreferenceStatus.RESOLVED or next_ == PurposePreferenceStatus.ARCHIVED
            case PurposePreferenceStatus.RESOLVED:
                match next_:
                    case PurposePreferenceStatus.ARCHIVED:
                        return True
                return False
            case PurposePreferenceStatus.REOPENED:
                match next_:
                    case PurposePreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + self.score, 2)

    def copy(self) -> PurposePreference:
        return PurposePreference(
            code=self.code,
            name=self.name,
            region=self.region,
            unit=self.unit,
            score=self.score,
            watermark=self.watermark,
            model_id=self.model_id,
            attributes=self.attributes,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_purpose_preference(code: str, name: str) -> PurposePreference:
    """Starts a purpose preference in status open."""
    return PurposePreference(
        code=code,
        name=name,
        region="",
        unit="",
        score=0.0,
        watermark=0,
        model_id="",
        attributes={},
        contact_email="",
        duration_minutes=0,
        status=PurposePreferenceStatus.OPEN,
    )


class PurposePreferenceRule(Protocol):
    """A rule a purpose preference must pass. Check returns its problems, or none."""

    def check(self, item: PurposePreference) -> list[str]: ...


@dataclass
class PurposePreferenceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PurposePreference) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PurposePreferenceRequiredCodeRule:
    message: str

    def check(self, item: PurposePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: PurposePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposePreferenceNameLengthRule:
    max_length: int

    def check(self, item: PurposePreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposePreferenceValidator:
    """Runs every rule of a purpose preference."""

    rules: list[PurposePreferenceRule]

    def validate(self, item: PurposePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_preference_validator() -> PurposePreferenceValidator:
    return PurposePreferenceValidator(
        rules=[PurposePreferenceWatermarkRangeRule(min=32, max=86400), PurposePreferenceRequiredCodeRule(message="purpose preference needs an entry"), PurposePreferenceCodePrefixRule(prefix="Q"), PurposePreferenceNameLengthRule(max_length=1000)],
    )


class PurposePreferenceStore(Protocol):
    """Keeps purpose preferences by code."""

    def find(self, code: str) -> PurposePreference | None: ...

    def save(self, item: PurposePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposePreference]: ...


@dataclass
class MemoryPurposePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposePreference]
    order: list[str]

    def find(self, code: str) -> PurposePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposePreference) -> None:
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

    def list(self) -> list[PurposePreference]:
        out: list[PurposePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_preference_store() -> PurposePreferenceStore:
    return MemoryPurposePreferenceStore(items={}, order=[])


@dataclass
class CachedPurposePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposePreferenceStore
    entries: dict[str, PurposePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposePreference]:
        return self.inner.list()


def new_cached_purpose_preference_store(
    inner: MemoryPurposePreferenceStore,
    ttl: int,
    clock: Clock,
) -> PurposePreferenceStore:
    return CachedPurposePreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposePreferenceQuery:
    """Selects purpose preferences. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposePreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposePreference]) -> list[PurposePreference]:
        matched: list[PurposePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_preferences(
    store: PurposePreferenceStore,
    query: PurposePreferenceQuery,
) -> list[PurposePreference]:
    return query.apply(store.list())


class PurposePreferenceModifier(Protocol):
    """One step of the purpose preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposePreference, value: float) -> float: ...


@dataclass
class FlaggedPurposePreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposePreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPurposePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPurposePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposePreferenceWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: PurposePreference, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RegionPurposePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PurposePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPurposePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PurposePreferenceEngine:
    """Runs the purpose preference steps in order and keeps a trace of each."""

    steps: list[PurposePreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposePreference) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PurposePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_preference_engine(flags: Registry) -> PurposePreferenceEngine:
    return PurposePreferenceEngine(
        steps=[FlaggedPurposePreferenceAdjuster(flags=flags, flag="purpose-preference-batched", percent=-8.6), RoundingPurposePreferenceAdjuster(step=5.0), PercentPurposePreferenceAdjuster(percent=19.3), PurposePreferenceWatermarkOffsetAdjuster(weight=0.35), RegionPurposePreferenceAdjuster(factors={"retail": 0.98}), MinimumPurposePreferenceAdjuster(minimum=16.9)],
        trace=[],
        floor=2.7,
        ceiling=34090.4,
    )


@dataclass
class PurposePreferenceView:
    """How screens and exports show a purpose preference."""

    code: str
    name: str
    region: str
    unit_text: str
    score: str
    watermark_text: str
    model_id: str
    contact_email: str
    duration_minutes: str
    status_label: str


def to_purpose_preference_view(item: PurposePreference) -> PurposePreferenceView:
    return PurposePreferenceView(
        code=truncate(item.code, 64),
        name=item.name,
        region=truncate(item.region, 64),
        unit_text=truncate(item.unit, 64),
        score=format(item.score, ".2f"),
        watermark_text=str(item.watermark),
        model_id=item.model_id,
        contact_email=item.contact_email,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_preference_views(items: list[PurposePreference]) -> list[PurposePreferenceView]:
    views: list[PurposePreferenceView] = []
    for item in items:
        views.append(to_purpose_preference_view(item))
    return views


def sum_purpose_preference_view(view: PurposePreferenceView) -> float:
    parsed_score = float(view.score)
    parsed_watermark = int(view.watermark_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_score + float(parsed_watermark) + float(parsed_duration_minutes)


@dataclass
class PurposePreferenceReport:
    """Totals of purpose preferences by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_purpose_preference_report(
    title: str,
    items: list[PurposePreference],
    clock: Clock,
) -> PurposePreferenceReport:
    groups: dict[str, list[PurposePreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposePreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PurposePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_purpose_preference(score: float) -> str:
    """Names the band a purpose preference score falls in."""
    if score < 30.2:
        return "ok"
    if score < 37.5:
        return "watch"
    return "critical"


def merge_purpose_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_purpose_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
