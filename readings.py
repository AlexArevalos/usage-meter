"""Local snapshots and conversions for the two Windows clients."""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from uuid import UUID

HOME = Path.home()
LOCAL = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local")
ROAMING = Path(os.environ.get("APPDATA") or HOME / "AppData/Roaming")
DATA = LOCAL / "Usage Meter"
CLAUDE = HOME / ".claude.json"
DESKTOP = ROAMING / "Claude"
CODEX = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
SOURCE_FILES = (CLAUDE, DESKTOP / "plan-usage-history.json", DESKTOP / "config.json")


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def epoch(value: object) -> int:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (OSError, ValueError, OverflowError):
            return 0
    return int(value) if number(value) and 0 < value < 32503680000 else 0


def minutes_label(minutes: int | None, fallback: str) -> str:
    if minutes == 10080:
        return "Weekly"
    if not number(minutes) or minutes <= 0:
        return fallback
    if minutes % 1440 == 0:
        return f"{int(minutes // 1440)}d"
    if minutes % 60 == 0:
        return f"{int(minutes // 60)}h"
    return f"{minutes:g}m"


@dataclass(frozen=True)
class Forecast:
    label: str
    hit_at: float | None
    left: float
    span: float
    recent: bool


@dataclass(frozen=True)
class Window:
    label: str
    used: float
    reset: int = 0
    minutes: int = 0
    precise: float | None = None

    @property
    def reading(self) -> float:
        return self.precise if self.precise is not None else self.used

    def expired(self, when: float, now: float) -> bool:
        if self.reset:
            return self.reset <= now
        return now - when >= (self.minutes or 10080) * 60

    def display(self, remaining: bool) -> str:
        n = (100 - self.used) if remaining else self.used
        return f"{n:g}%"

    def forecast(self, observed: float, now: float, samples: list[list[float]]) -> Forecast | None:
        if (not self.reset or not self.minutes or self.reset <= now or self.used >= 100
                or not -60 <= now - observed <= 3600 or self.reading <= 0):
            return None
        # Until we have enough measured change, use the whole quota window so far.
        start = self.reset - self.minutes * 60
        baseline = 0.0
        recent = False
        if samples and observed - start > 86400:
            first, value = samples[0]
            if 4 * 3600 <= observed - first <= 86400 and start <= first:
                start, baseline, recent = first, value, True
        elapsed = observed - start
        if elapsed < min(3600, self.minutes * 60 / 10) or self.reading < baseline:
            return None
        rate = (self.reading - baseline) / elapsed
        left = 100 - self.reading - rate * (self.reset - observed)
        hit = observed + (100 - self.reading) / rate if left < 0 else None
        return Forecast(self.label, hit, max(0.0, left), elapsed, recent)


@dataclass
class Account:
    key: str
    name: str
    plan: str = ""
    updated: float = 0
    windows: list[Window] = field(default_factory=list)
    source: str = ""
    history: dict[str, list[list[float]]] = field(default_factory=dict, repr=False)

    @property
    def provider(self) -> str:
        return self.key.split(":", 1)[0]

    def forecasts(self, now: float) -> list[Forecast]:
        results = [win.forecast(self.updated, now, self.history.get(win.label, []))
                   for win in self.windows]
        return sorted((r for r in results if r),
                      key=lambda r: (r.hit_at is None, r.hit_at or r.left))


def add(windows: list[Window], label: str, used: object, reset: object = None,
        minutes: int = 0, precise: object = None) -> None:
    if number(used) and used >= 0:
        detail = precise if number(precise) and 0 <= precise <= 100 and abs(precise - used) <= 1 else None
        windows.append(Window(label, min(100, round(used, 1)), epoch(reset), minutes or 0, detail))


def claude_windows(usage: dict) -> list[Window]:
    result: list[Window] = []
    session = usage.get("five_hour") or {}
    add(result, "5h", session.get("utilization"), session.get("resets_at"), 300,
        session.get("utilization_precise"))
    week = usage.get("seven_day") or {}
    add(result, "Weekly", week.get("utilization"), week.get("resets_at"), 10080,
        week.get("utilization_precise"))
    for limit in usage.get("limits") or []:
        kind = limit.get("kind")
        if kind == "weekly_all":
            label, minutes = "Weekly", 10080
        elif kind in ("session", "five_hour", "session_all"):
            label, minutes = "5h", 300
        elif kind == "weekly_scoped":
            scope = limit.get("scope") or {}
            target = scope.get("model") or scope.get("surface") or {}
            label = target.get("display_name") or str(limit.get("scope_key") or "Scoped").title()
            minutes = 10080
        else:
            continue
        if not any(w.label == label for w in result):
            add(result, label, limit.get("percent"), limit.get("resets_at"), minutes,
                limit.get("percent_precise"))
    for name in ("Opus", "Sonnet", "Cowork"):
        extra = usage.get("seven_day_" + name.lower()) or {}
        if not any(w.label == name for w in result):
            add(result, name, extra.get("utilization"), extra.get("resets_at"), 10080)
    return result


def codex_account(identity: dict, data: dict, now: float) -> Account:
    email = identity.get("email")
    account_id = data.get("accountId")
    if identity.get("type") != "chatgpt" or not (account_id or email):
        raise ValueError("Sign in to Codex with ChatGPT")
    buckets = data.get("rateLimitsByLimitId") or {"codex": data.get("rateLimits")}
    result: list[Window] = []
    for key in sorted(buckets, key=lambda k: (k != "codex", k)):
        bucket = buckets[key] or {}
        title = (bucket.get("limitName") or key).replace("codex_", "").replace("_", " ")
        for part in ("primary", "secondary"):
            raw = bucket.get(part) or {}
            minutes = raw.get("windowDurationMins")
            label = minutes_label(minutes, part.capitalize())
            if key != "codex":
                label = f"{title} {label}"
            add(result, label, raw.get("usedPercent"), raw.get("resetsAt"), minutes)
    if not result:
        raise ValueError("Codex did not report a percentage")
    plan = identity.get("planType") or (data.get("rateLimits") or {}).get("planType") or ""
    return Account(f"Codex:{account_id or ''}:{(email or '').casefold()}", email or "ChatGPT account",
                   plan.title(), now, result, "Codex")


def identity_labels(config: dict) -> dict[str, str]:
    info = config.get("oauthAccount") or {}
    labels = {}
    org = info.get("organizationUuid")
    name = info.get("organizationName") or ""
    email = info.get("emailAddress")
    if org and email:
        labels[org] = email if not name or name == f"{email}'s Organization" else name
    for account in (config.get("knownAccounts") or {}).values():
        for uid, label in (account.get("organizations") or {}).items():
            if label and uid not in labels:
                labels[uid] = label.removesuffix("'s Organization")
    return labels


def claude_readings(config: dict, history: dict, names: dict[str, str],
                    now: float, previous: dict[str, Account]) -> list[Account]:
    latest: dict[str, Account] = {}
    user = config.get("oauthAccount") or {}
    cli_org = user.get("organizationUuid")
    cache = config.get("cachedUsageUtilization") or {}
    names.update(identity_labels(config))
    for sample in history.get("samples") or []:
        org, timestamp, values = sample.get("org"), sample.get("t"), sample.get("u") or {}
        if not org or not number(timestamp):
            continue
        when = timestamp / 1000
        if when <= 0 or when > now + 60 or now - when >= 7 * 86400:
            continue
        if org in latest and latest[org].updated >= when:
            continue
        windows: list[Window] = []
        add(windows, "5h", values.get("fh"), minutes=300)
        add(windows, "Weekly", values.get("sd"), minutes=10080)
        if windows:
            latest[org] = Account("Claude:" + org, names.get(org, "Workspace " + org[:6]),
                                  "", when, windows, "Claude Desktop")

    # Claude's CLI cache identifies a login. It can outlive an organization switch.
    when = cache.get("fetchedAtMs")
    if (cli_org and user.get("accountUuid") and cache.get("accountUuid") == user["accountUuid"]
            and number(when) and 0 < when <= (now + 60) * 1000):
        key = "Claude:" + cli_org
        old = previous.get(key)
        same = old and old.source == "Claude Code" and old.updated == when / 1000
        another = any(x.source == "Claude Code" and x.key != key and x.updated == when / 1000
                      for x in previous.values())
        current = same or (not another and when >= (user.get("profileFetchedAt") or 0))
        windows = claude_windows(cache.get("utilization") or {})
        if current and windows and (cli_org not in latest or when / 1000 >= latest[cli_org].updated):
            latest[cli_org] = Account(key, names.get(cli_org, "Workspace " + cli_org[:6]),
                                      user.get("planDisplayName") or "", when / 1000, windows,
                                      "Claude Code")
    if cli_org and cli_org in latest and user.get("planDisplayName"):
        latest[cli_org].plan = user["planDisplayName"]
    if cli_org and cli_org not in latest and "Claude:" + cli_org not in previous:
        latest[cli_org] = Account("Claude:" + cli_org, names.get(cli_org, "Workspace " + cli_org[:6]),
                                  user.get("planDisplayName") or "")
    return list(latest.values())


def weekly_reset(desktop: Path, org: str, observed: float) -> int:
    owners = [key for key, orgs in read_json(desktop / "clear-organizations.json").items()
              if isinstance(orgs, list) and org in orgs]
    if len(owners) != 1:
        return 0
    try:
        folder = desktop / "claude-code-sessions" / str(UUID(owners[0])) / str(UUID(org))
    except ValueError:
        return 0

    # Desktop writes the 100% sample and the structured limit notice separately.
    week = 7 * 86400
    latest, reset = 0, 0
    for path in sorted(folder.glob("local_*.json"), key=stamp, reverse=True):
        if stamp(path) / 1e9 < observed - week:
            continue
        entry = read_json(path)
        mark = entry.get("priorErrorMark")
        if entry.get("recordKind") != "ccd" or not isinstance(mark, dict):
            continue
        limit, at = mark.get("planLimit"), mark.get("at")
        if not isinstance(limit, dict) or limit.get("limit") != "seven_day":
            continue
        end = limit.get("resetsAt")
        if not (number(at) and number(end)):
            continue
        at, end = at / 1000, epoch(end / 1000)
        if (latest < at <= observed + 60 and max(observed, at) < end
                and end <= min(observed, at) + week + 60):
            latest, reset = at, end
            if abs(at - observed) < 1:
                break
    return reset


def recent_samples(points: list, win: Window, observed: float) -> list[list[float]]:
    cutoff = max(observed - 86400, win.reset - win.minutes * 60)
    kept: list[list[float]] = []
    for point in points:
        if not isinstance(point, list) or len(point) != 2 or not all(map(number, point)):
            continue
        at, used = point
        if not (cutoff <= at < observed and 0 <= used <= 100):
            continue
        if kept and used < kept[-1][1]:
            kept.clear()
        if not kept or at - kept[-1][0] >= 900:
            kept.append([at, used])
    return kept if kept and kept[-1][1] <= win.reading else []


class Book:
    def __init__(self, path: Path = DATA / "readings.json") -> None:
        self.path = path
        raw = read_json(path)
        self.accounts: dict[str, Account] = {}
        self.aliases: dict[str, str] = raw.get("aliases") or {}
        self.hidden: set[str] = set(raw.get("hidden") or [])
        self.names: dict[str, str] = {}
        for item in raw.get("accounts") or []:
            try:
                a = Account(**{**item, "windows": [Window(**w) for w in item["windows"]]})
                history = a.history if isinstance(a.history, dict) else {}
                a.history = {w.label: recent_samples(history[w.label], w, a.updated)
                             for w in a.windows if w.reset and isinstance(history.get(w.label), list)}
                self.accounts[a.key] = a
                if a.provider == "Claude":
                    self.names[a.key.split(":", 1)[1]] = a.name
            except (TypeError, KeyError, ValueError):
                continue
        self.cli = self.desktop = self.codex = ""
        self.changed = False
        self.retry_notice_at = 0
        self.checked_notices: dict[str, float] = {}

    def merge(self, a: Account) -> None:
        old = self.accounts.get(a.key)
        if old:
            if old.updated > a.updated:
                return
            if not a.plan:
                a.plan = old.plan
            prior = {w.label: w for w in old.windows}
            for i, w in enumerate(a.windows):
                last = prior.get(w.label)
                if not last or last.minutes != w.minutes or old.plan != a.plan:
                    continue
                if (a.source == "Claude Desktop" and not w.reset
                        and last.reset > a.updated and last.used <= w.used):
                    w = a.windows[i] = replace(w, reset=last.reset)
                if (not w.reset or last.reset != w.reset or last.reading > w.reading
                        or w.used >= 100 or w.reset <= a.updated):
                    continue
                points = old.history.get(w.label, []) + [[old.updated, last.reading]]
                kept = recent_samples(points, w, a.updated)
                if kept:
                    a.history[w.label] = kept
            if a == old:
                return
        self.accounts[a.key] = a
        self.changed = True

    def collect(self) -> None:
        config, history, desktop = (read_json(p) for p in SOURCE_FILES)
        self.cli = "Claude:" + ((config.get("oauthAccount") or {}).get("organizationUuid") or "")
        self.desktop = "Claude:" + (desktop.get("lastActiveOrgUuid") or "")
        now = time.time()
        for a in claude_readings(config, history, self.names, now, self.accounts):
            self.merge(a)
        self.fill_cooldowns(DESKTOP, now)
        for a in self.accounts.values():
            if a.provider != "Claude" or now - a.updated > 3600:
                continue
            for win in a.windows:
                if win.label != "Weekly" or not win.reset or win.used >= 100 or win.label in a.history:
                    continue
                points = sorted([s["t"] / 1000, s["u"]["sd"]] for s in history.get("samples") or []
                                if s.get("org") == a.key.removeprefix("Claude:") and number(s.get("t"))
                                and number((s.get("u") or {}).get("sd")))
                kept = recent_samples(points, win, a.updated)
                if kept:
                    a.history[win.label] = kept
                    self.changed = True

    def fill_cooldowns(self, desktop: Path, now: float) -> None:
        self.retry_notice_at = 0
        for a in self.accounts.values():
            if a.source != "Claude Desktop" or self.checked_notices.get(a.key) == a.updated:
                continue
            for i, win in enumerate(a.windows):
                if win.label != "Weekly" or win.used != 100 or win.reset or win.expired(a.updated, now):
                    continue
                reset = weekly_reset(desktop, a.key.removeprefix("Claude:"), a.updated)
                if reset:
                    a.windows[i] = replace(win, reset=reset)
                    self.changed = True
                elif now - a.updated < 60:
                    self.retry_notice_at = now + 20
                else:
                    self.checked_notices[a.key] = a.updated

    def save(self) -> None:
        if not self.changed:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"accounts": [asdict(a) for a in self.accounts.values()],
                                    "aliases": self.aliases, "hidden": sorted(self.hidden)},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self.path)
        self.changed = False

    def active(self, account: Account) -> bool:
        return account.key in (self.cli, self.desktop, self.codex)

    def title(self, account: Account) -> str:
        return self.aliases.get(account.key) or account.name

    def visible(self, provider: str) -> list[Account]:
        entries = (a for a in self.accounts.values()
                   if a.provider == provider and a.key not in self.hidden)
        return sorted(entries, key=lambda a: (not self.active(a), -a.updated, self.title(a)))
