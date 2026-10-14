"""Default throttle overrides: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.template.global_cursor_exception import GlobalCursorException
from acme_data.domains.ingestion.cursor.template.scheduled_cursor_template import classify_scheduled_cursor_template
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultThrottleOverrideStatus(StrEnum):
    """Where a default throttle override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultThrottleOverride:
    """One default throttle override, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    schema_version: int
    margin: float
    capacity: int
    status: DefaultThrottleOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleOverrideStatus) -> bool:
        match self.status:
            case DefaultThrottleOverrideStatus.CREATED:
                return next_ == DefaultThrottleOverrideStatus.VALIDATED or next_ == DefaultThrottleOverrideStatus.PUBLISHED
            case DefaultThrottleOverrideStatus.VALIDATED:
                match next_:
                    case DefaultThrottleOverrideStatus.RETIRED:
                        return True
                return False
            case DefaultThrottleOverrideStatus.PUBLISHED:
                return next_ == DefaultThrottleOverrideStatus.RETIRED
        return False

    def move_to(self, next_: DefaultThrottleOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'default throttle override'} {self.code}"

    def effective_total(self) -> float:
        return round(self.margin + float(self.schema_version), 2)

    def copy(self) -> DefaultThrottleOverride:
        return DefaultThrottleOverride(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            schema_version=self.schema_version,
            margin=self.margin,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_throttle_override(code: str, name: str) -> DefaultThrottleOverride:
    """Starts a default throttle override in status created."""
    return DefaultThrottleOverride(
        code=code,
        name=name,
        feature_name="",
        schema_version=0,
        margin=0.0,
        capacity=0,
        status=DefaultThrottleOverrideStatus.CREATED,
    )


class DefaultThrottleOverrideRule(Protocol):
    """A rule a default throttle override must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleOverride) -> list[str]: ...


@dataclass
class DefaultThrottleOverrideCodeLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleOverrideRequiredNameRule:
    message: str

    def check(self, item: DefaultThrottleOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultThrottleOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class DefaultThrottleOverrideRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultThrottleOverride) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleOverrideNameLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleOverrideValidator:
    """Runs every rule of a default throttle override."""

    rules: list[DefaultThrottleOverrideRule]

    def validate(self, item: DefaultThrottleOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultThrottleOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_override_validator() -> DefaultThrottleOverrideValidator:
    return DefaultThrottleOverrideValidator(
        rules=[DefaultThrottleOverrideCodeLengthRule(max_length=1000), DefaultThrottleOverrideRequiredNameRule(message="default throttle override needs a value"), DefaultThrottleOverrideAllowedNameRule(allowed=["adaptive", "lenient", "global"]), DefaultThrottleOverrideRequiredFeatureNameRule(message="default throttle override needs an entry"), DefaultThrottleOverrideNameLengthRule(max_length=64)],
    )


class DefaultThrottleOverrideStore(Protocol):
    """Keeps default throttle overrides by code."""

    def find(self, code: str) -> DefaultThrottleOverride | None: ...

    def save(self, item: DefaultThrottleOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleOverride]: ...


@dataclass
class MemoryDefaultThrottleOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleOverride]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleOverride) -> None:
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

    def list(self) -> list[DefaultThrottleOverride]:
        out: list[DefaultThrottleOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_override_store() -> DefaultThrottleOverrideStore:
    return MemoryDefaultThrottleOverrideStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleOverrideStore
    entries: dict[str, DefaultThrottleOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleOverride]:
        return self.inner.list()


def new_cached_default_throttle_override_store(
    inner: MemoryDefaultThrottleOverrideStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleOverrideStore:
    return CachedDefaultThrottleOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleOverrideQuery:
    """Selects default throttle overrides. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleOverride]) -> list[DefaultThrottleOverride]:
        matched: list[DefaultThrottleOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_overrides(
    store: DefaultThrottleOverrideStore,
    query: DefaultThrottleOverrideQuery,
) -> list[DefaultThrottleOverride]:
    return query.apply(store.list())


class DefaultThrottleOverrideAdjuster(Protocol):
    """One step of the default throttle override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float: ...


@dataclass
class MinimumDefaultThrottleOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultThrottleOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDefaultThrottleOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultThrottleOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultThrottleOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultThrottleOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultThrottleOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultThrottleOverrideEngine:
    """Runs the default throttle override steps in order and keeps a trace of each."""

    steps: list[DefaultThrottleOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultThrottleOverride) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultThrottleOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_throttle_override_engine(flags: Registry) -> DefaultThrottleOverrideEngine:
    return DefaultThrottleOverrideEngine(
        steps=[MinimumDefaultThrottleOverrideAdjuster(minimum=33.4), CapDefaultThrottleOverrideAdjuster(cap=29752.0), NameDefaultThrottleOverrideAdjuster(factors={"south": 1.37, "online": 0.88, "west": 1.01}), FlaggedDefaultThrottleOverrideAdjuster(flags=flags, flag="default-throttle-override-legacy", percent=5.9), RoundingDefaultThrottleOverrideAdjuster(step=0.25), PercentDefaultThrottleOverrideAdjuster(percent=8.9)],
        trace=[],
        floor=2.3,
        ceiling=54038.7,
    )


@dataclass
class DefaultThrottleOverrideReport:
    """Totals of default throttle overrides by name."""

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


def build_default_throttle_override_report(
    title: str,
    items: list[DefaultThrottleOverride],
    clock: Clock,
) -> DefaultThrottleOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultThrottleOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultThrottleOverrideDesk:
    """Moves default throttle overrides through their life cycle and keeps a journal of what it did."""

    store: DefaultThrottleOverrideStore
    validator: DefaultThrottleOverrideValidator
    clock: Clock
    journal: list[str]
    engine: DefaultThrottleOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultThrottleOverrideStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultThrottleOverrideStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle override {code} not found")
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


def new_default_throttle_override_desk(
    store: DefaultThrottleOverrideStore,
    clock: Clock,
    flags: Registry,
) -> DefaultThrottleOverrideDesk:
    return DefaultThrottleOverrideDesk(
        store=store,
        validator=default_default_throttle_override_validator(),
        clock=clock,
        journal=[],
        engine=default_default_throttle_override_engine(flags),
    )


def probe_default_throttle_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-throttle-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_throttle_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_default_throttle_override_code(code: str) -> str:
    """Puts a default throttle override code in its canonical DTO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DTO-"):
        return clean
    return f"DTO-{clean.replace(' ', '-')}"


def default_throttle_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29632.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29632.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_cursor_exceptions_for_override(items: list[GlobalCursorException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_throttle_overrides_from_exception(
    items: list[GlobalCursorException],
) -> list[DefaultThrottleOverride]:
    out: list[DefaultThrottleOverride] = []
    for item in items:
        derived = new_default_throttle_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_default_throttle_override(item: DefaultThrottleOverride) -> str:
    return classify_scheduled_cursor_template(item.effective_total())
