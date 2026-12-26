import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from readings import (Account, Book, Window, claude_readings, claude_windows,
                      codex_account, identity_labels, minutes_label, recent_samples, weekly_reset)
from panel import age, countdown, forecast_text
from meter import pc_in_use

NOW = 1798312800


def identity(email: str) -> dict:
    return {"email": email, "type": "chatgpt", "planType": "pro"}


def quota(uid: str, used: float) -> dict:
    return {"accountId": uid,
            "rateLimits": {"primary": {"usedPercent": used, "windowDurationMins": 10080,
                                       "resetsAt": NOW + 86400}}}


def claude_config() -> dict:
    return {"oauthAccount": {"accountUuid": "user", "organizationUuid": "personal",
                             "organizationName": "work@example.org's Organization",
                             "emailAddress": "work@example.org", "planDisplayName": "Ultra",
                             "profileFetchedAt": (NOW - 230) * 1000},
            "knownAccounts": {"user": {"organizations": {"team": "Work"}}},
            "cachedUsageUtilization": {"accountUuid": "user", "fetchedAtMs": NOW * 1000,
                                       "utilization": {"five_hour": None,
                                                       "seven_day": {"utilization": 20},
                                                       "limits": [{"kind": "weekly_all", "percent": 20},
                                                                  {"kind": "weekly_scoped", "percent": 7,
                                                                   "scope": {"model": {"display_name": "Fable"}}}]}}}


def desktop(org: str, when: int, **values: int) -> dict:
    return {"org": org, "t": when * 1000, "u": values}


class ForecastTests(unittest.TestCase):
    def test_average_since_start_if_no_saved_samples(self) -> None:
        weekly = Window("Weekly", 30, NOW + 5 * 86400, 10080)
        estimate = weekly.forecast(NOW, NOW, [])
        self.assertAlmostEqual(estimate.hit_at, NOW + (70 / 30) * 2 * 86400)
        self.assertFalse(estimate.recent)
        self.assertIn("Weekly limit around", forecast_text(estimate, NOW))
        light = Window("Weekly", 10, NOW + 5 * 86400, 10080).forecast(NOW, NOW, [])
        self.assertIsNone(light.hit_at)
        self.assertAlmostEqual(light.left, 65)
        self.assertEqual(forecast_text(light, NOW), "Est. 65% left at weekly reset")

    def test_recent_pace_replaces_weekly_average(self) -> None:
        w = Window("Weekly", 30, NOW + 4 * 86400, 10080)
        measured = w.forecast(NOW, NOW, [[NOW - 6 * 3600, 15]])
        self.assertTrue(measured.recent)
        self.assertEqual(measured.hit_at, NOW + 28 * 3600)
        self.assertFalse(w.forecast(NOW, NOW, [[NOW - 30 * 60, 5]]).recent)
        self.assertEqual(w.forecast(NOW, NOW, [[NOW - 6 * 3600, 30]]).left, 70)

    def test_limit_in_minutes_and_passed_estimate(self) -> None:
        estimate = Window("5h", 75, NOW + 4 * 3600, 300).forecast(NOW, NOW, [])
        self.assertEqual(estimate.hit_at, NOW + 1200)
        self.assertEqual(forecast_text(estimate, NOW), "5h limit in about 20 min")
        self.assertIn("Refresh", forecast_text(estimate, NOW + 1201))

    def test_short_missing_expired_stale_and_used_up(self) -> None:
        for w in (Window("Weekly", 33), Window("Weekly", 100, NOW + 10000, 10080),
                  Window("Weekly", 0, NOW + 10000, 10080), Window("Weekly", 5, NOW, 10080),
                  Window("5h", 20, NOW + 5 * 3600 - 120, 300)):
            self.assertIsNone(w.forecast(NOW, NOW, []))
        self.assertIsNone(Window("Weekly", 50, NOW + 7200, 10080).forecast(NOW, NOW + 3601, []))

    def test_forecast_selects_first_limit_and_uses_precise_percent(self) -> None:
        data = {"seven_day": {"utilization": 4, "utilization_precise": 3.1, "resets_at": NOW + 86400},
                "limits": [{"kind": "weekly_scoped", "percent": 90, "percent_precise": 89.2,
                            "scope_key": "fable", "resets_at": NOW + 4 * 86400}]}
        a = Account("Claude:a", "Personal", "", NOW, claude_windows(data))
        fable, overall = a.forecasts(NOW)
        self.assertEqual(fable.label, "Fable")
        self.assertAlmostEqual(fable.hit_at, NOW + 10.8 * 3 * 86400 / 89.2)
        self.assertAlmostEqual(overall.left, 100 - 3.1 * 7 / 6)
        self.assertEqual(a.windows[0].display(False), "4%")

    def test_history_survives_restart_and_does_not_cross_resets_or_accounts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snap.json"
            b = Book(path)
            for when, pct in [(NOW-18000, 20), (NOW-18000, 20), (NOW-7200, 40), (NOW, 50)]:
                b.merge(codex_account(identity("work@test"), quota("a", pct), when))
            b.merge(codex_account(identity("other@test"), quota("b", 3), NOW))
            b.save()
            b = Book(path)
            work = next(a for a in b.accounts.values() if a.name == "work@test")
            self.assertEqual(work.history["Weekly"], [[NOW-18000,20],[NOW-7200,40]])
            self.assertTrue(work.forecasts(NOW)[0].recent)
            self.assertFalse(next(a for a in b.accounts.values() if a.name == "other@test").history)
            renewed = quota("a", 65)
            renewed["rateLimits"]["primary"]["resetsAt"] += 86400
            b.merge(codex_account(identity("work@test"), renewed, NOW+300))
            self.assertFalse(b.accounts[work.key].history)

    def test_history_is_bounded_and_restarts_on_usage_drop(self) -> None:
        win = Window("Weekly", 55, NOW + 86400, 10080)
        samples = recent_samples([[NOW-i*60, 22] for i in range(5000,0,-1)], win, NOW)
        self.assertLessEqual(len(samples), 96)
        self.assertGreaterEqual(samples[0][0], NOW - 86400)
        self.assertEqual(recent_samples([[NOW-600,99]],win,NOW), [])
        self.assertEqual(recent_samples([["bad",1], [], None],win,NOW), [])

    def test_idle_checks_pause_and_handle_windows_timer_wrap(self) -> None:
        with patch("meter.win32api.GetTickCount", return_value=2_000_000):
            with patch("meter.win32api.GetLastInputInfo", return_value=1_000_000):
                self.assertFalse(pc_in_use())
            with patch("meter.win32api.GetLastInputInfo", return_value=1_999_000):
                self.assertTrue(pc_in_use())
        with patch("meter.win32api.GetTickCount", return_value=1000), \
                patch("meter.win32api.GetLastInputInfo", return_value=2**32 - 800):
            self.assertTrue(pc_in_use())


class CooldownTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.org = "11111111-1111-4111-8111-111111111111"
        self.owner = "22222222-2222-4222-8222-222222222222"
        self.index = self.root / "clear-organizations.json"
        self.index.write_text(json.dumps({self.owner: [self.org]}))
        self.folder = self.root / "claude-code-sessions" / self.owner / self.org
        self.folder.mkdir(parents=True)
        self.book = Book(self.root / "readings.json")
        samples = [desktop(self.org, NOW, sd=100, fh=0)]
        self.row = claude_readings({}, {"samples": samples}, {}, NOW, {})[0]
        self.book.merge(self.row)

    def notice(self, at: float, end: int, kind: str = "seven_day", number: int = 1) -> None:
        mark = {"at": int(at * 1000), "planLimit": {"limit": kind, "resetsAt": end * 1000}}
        entry = {"recordKind": "ccd", "priorErrorMark": mark, "error": "private-notice"}
        (self.folder / f"local_{number}.json").write_text(json.dumps(entry))

    def test_saved_weekly_limit_has_exact_countdown_across_restarts(self) -> None:
        self.notice(NOW - .15, NOW + 3600)
        self.book.fill_cooldowns(self.root, NOW + 3)
        self.assertEqual(self.row.windows[0].reset, 0)
        self.assertEqual(self.row.windows[1].reset, NOW + 3600)
        self.assertEqual(self.row.updated, NOW)
        self.assertFalse(self.book.active(self.row))
        self.book.save()
        self.assertNotIn("private-notice", self.book.path.read_text())
        restored = Book(self.book.path)
        with patch("readings.weekly_reset", side_effect=AssertionError("rescan")):
            restored.merge(claude_readings({}, {"samples": [desktop(self.org, NOW, sd=100)]},
                                          {}, NOW + 60, restored.accounts)[0])
            restored.fill_cooldowns(self.root, NOW + 60)
        win = restored.visible("Claude")[0].windows[0]
        self.assertEqual(win.reset, NOW + 3600)
        self.assertTrue(win.expired(NOW, NOW + 3600))

    def test_waits_for_late_notice_then_stops(self) -> None:
        self.book.fill_cooldowns(self.root, NOW + 1)
        self.assertEqual(self.book.retry_notice_at, NOW + 21)
        self.notice(NOW, NOW + 60)
        self.book.fill_cooldowns(self.root, NOW + 21)
        self.assertEqual(self.row.windows[1].reset, NOW + 60)
        self.assertEqual(self.book.retry_notice_at, 0)

    def test_miss_is_not_polled_for_every_local_update(self) -> None:
        self.book.fill_cooldowns(self.root, NOW + 65)
        self.assertFalse(self.book.retry_notice_at)
        with patch("readings.weekly_reset", side_effect=AssertionError("rescan")):
            self.book.fill_cooldowns(self.root, NOW + 120)

    def test_other_accounts_and_ambiguous_owners_are_ignored(self) -> None:
        self.notice(NOW, NOW + 3000)
        self.assertEqual(weekly_reset(self.root, self.owner, NOW), 0)
        self.index.write_text(json.dumps({self.owner: [self.org], self.org: [self.org]}))
        self.assertEqual(weekly_reset(self.root, self.org, NOW), 0)

    def test_ignores_prior_cycles_unrelated_limits_and_malformed_notices(self) -> None:
        self.notice(NOW - 86100, NOW - 5, number=1)
        self.notice(NOW - 1, NOW + 100, "five_hour", 2)
        self.notice(NOW - 1, NOW + 100, "seven_day_sonnet", 3)
        self.notice(NOW - 1, NOW + 8 * 86400, number=4)
        self.notice(NOW + 600, NOW + 800, number=5)
        (self.folder / "local_6.json").write_text('{"priorErrorMark":')
        self.assertEqual(weekly_reset(self.root, self.org, NOW), 0)

    def test_notice_does_not_overwrite_a_direct_timestamp_or_lower_reading(self) -> None:
        self.row.windows = [Window("Weekly", 100, NOW + 300, 10080)]
        with patch("readings.weekly_reset", side_effect=AssertionError("unnecessary scan")):
            self.book.fill_cooldowns(self.root, NOW)
            self.assertEqual(self.row.windows[0].reset, NOW + 300)
            self.row.windows = [Window("Weekly", 3, 0, 10080)]
            self.book.fill_cooldowns(self.root, NOW)
            self.assertEqual(self.row.windows[0].reset, 0)


class UsageTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "readings.json"
        self.book = Book(self.path)

    def test_codex_single_week_is_not_a_five_hour_quota(self) -> None:
        row = codex_account(identity("a@test"), quota("a", 0), NOW)
        self.assertEqual(row.windows, [Window("Weekly", 0, NOW + 86400, 10080)])
        self.assertEqual(row.windows[0].display(True), "100%")

    def test_codex_prefers_buckets_and_keeps_multiple_windows(self) -> None:
        data = quota("a", 99)
        data["rateLimitsByLimitId"] = {
            "codex": {"primary": {"usedPercent": 75, "windowDurationMins": 300},
                      "secondary": {"usedPercent": 30, "windowDurationMins": 10080}},
            "codex_spark": {"limitName": "Spark",
                            "primary": {"usedPercent": 9, "windowDurationMins": 60}},
            "empty": {"primary": {"usedPercent": None}, "secondary": None}}
        row = codex_account(identity("a@test"), data, NOW)
        self.assertEqual([(x.label, x.used) for x in row.windows],
                         [("5h", 75), ("Weekly", 30), ("Spark 1h", 9)])

    def test_missing_and_unsupported_are_never_presented_as_zero(self) -> None:
        for source in ({}, {"rateLimits": {"primary": {"usedPercent": None}}}):
            with self.assertRaises(ValueError):
                codex_account(identity("a@test"), source, NOW)
        with self.assertRaises(ValueError):
            codex_account({"type": "apiKey"}, quota("a", 10), NOW)
        self.assertFalse(claude_windows({"five_hour": None, "seven_day": {}}))

    def test_switch_sign_out_and_restart(self) -> None:
        a = codex_account(identity("one@test"), quota("same-team", 95), NOW)
        b = codex_account(identity("two@test"), quota("same-team", 5), NOW + 2)
        personal = codex_account(identity("two@test"), quota("private", 17), NOW + 1)
        for row in (a, b, personal):
            self.book.merge(row)
            self.book.codex = row.key
        self.assertEqual(len(self.book.accounts), 3)
        self.assertEqual(self.book.visible("Codex")[0], personal)
        self.book.codex = ""
        self.assertFalse(any(self.book.active(x) for x in (a, b, personal)))
        self.book.hidden.add(a.key)
        self.book.aliases[b.key] = "Studio"
        self.book.changed = True
        self.book.save()
        restored = Book(self.path)
        self.assertEqual(restored.accounts, self.book.accounts)
        self.assertEqual(restored.visible("Codex"), [b, personal])
        self.assertEqual(restored.title(b), "Studio")
        self.assertFalse(restored.active(personal))

    def test_older_data_does_not_replace_new_data(self) -> None:
        self.book.merge(codex_account(identity("a@test"), quota("a", 57), NOW))
        self.book.merge(codex_account(identity("a@test"), quota("a", 2), NOW - 1))
        self.assertEqual(self.book.visible("Codex")[0].windows[0].used, 57)

    def test_claude_desktop_multiple_workspaces_and_cache(self) -> None:
        config = claude_config()
        samples = [desktop("personal", NOW - 20, sd=0), desktop("team", NOW - 5, fh=0, sd=0),
                   desktop("team", NOW - 50, sd=9), desktop("old", NOW - 7 * 86400, sd=20),
                   desktop("other", NOW - 60, sd=100, xu=42)]
        rows = claude_readings(config, {"samples": samples}, {"other": "Private"}, NOW, {})
        result = {a.name: [(w.label, w.used) for w in a.windows] for a in rows}
        self.assertEqual(result, {"work@example.org": [("Weekly", 20), ("Fable", 7)],
                                  "Work": [("5h", 0), ("Weekly", 0)], "Private": [("Weekly", 100)]})

    def test_claude_cache_cannot_follow_user_into_another_org(self) -> None:
        config = claude_config()
        row = claude_readings(config, {}, {}, NOW, {})[0]
        config["oauthAccount"]["organizationUuid"] = "team"
        rows = claude_readings(config, {}, {}, NOW, {row.key: row})
        self.assertFalse(rows[0].windows)
        config["oauthAccount"]["profileFetchedAt"] = (NOW + 5) * 1000
        self.assertFalse(claude_readings(config, {}, {}, NOW, {})[0].windows)
        config["oauthAccount"]["accountUuid"] = "someone-else"
        config["oauthAccount"]["profileFetchedAt"] = (NOW - 5) * 1000
        self.assertFalse(claude_readings(config, {}, {}, NOW, {})[0].windows)

    def test_claude_current_reset_survives_newer_desktop_reading(self) -> None:
        config = claude_config()
        when = NOW + 3600
        config["cachedUsageUtilization"]["utilization"]["seven_day"]["resets_at"] = when
        self.book.merge(claude_readings(config, {}, {}, NOW, {})[0])
        for t in (NOW + 10, when + 5):
            rows = claude_readings(config, {"samples": [desktop("personal", t, sd=25)]},
                                    {}, t, self.book.accounts)
            self.book.merge(rows[0])
            self.assertEqual(self.book.visible("Claude")[0].windows[0].reset, when if t < when else 0)

    def test_credential_and_history_fields_are_not_saved(self) -> None:
        config = claude_config()
        config.update({"auth": "do-not-store", "projects": ["do-not-store"]})
        data = quota("id", 23)
        data["debug"] = "do-not-store"
        self.book.merge(codex_account(identity("name@test"), data, NOW))
        self.book.merge(claude_readings(config, {}, {}, NOW, {})[0])
        self.book.save()
        self.assertNotIn("do-not-store", self.path.read_text())
        self.assertEqual(identity_labels(config)["team"], "Work")

    def test_expired_rate_not_shown_as_fresh(self) -> None:
        win = Window("Weekly", 100, NOW, 10080)
        self.assertTrue(win.expired(NOW - 1, NOW))
        self.assertFalse(win.expired(NOW - 1, NOW - 1))
        self.assertEqual(win.display(True), "0%")
        self.assertTrue(Window("5h", 0, 0, 300).expired(NOW, NOW + 18000))
        self.assertTrue(Window("Weekly", 5, 0, 10080).expired(NOW, NOW + 604800))

    def test_unreadable_snapshots_are_safe(self) -> None:
        self.path.write_text("{")
        self.assertFalse(Book(self.path).accounts)
        self.path.write_text(json.dumps({"accounts": [{"broken": True}]}))
        self.assertFalse(Book(self.path).accounts)

    def test_localized_timestamp_and_percent(self) -> None:
        windows = claude_windows({"five_hour": {"utilization": 23.5,
                                                "resets_at": "2026-12-31T16:00:00+00:00"}})
        self.assertEqual(windows[0].reset, 1798732800)
        self.assertEqual(windows[0].display(True), "76.5%")
        self.assertEqual(minutes_label(60.0, "Primary"), "1h")
        self.assertEqual(minutes_label(None, "Primary"), "Primary")
        self.assertEqual(age(0), "now")
        self.assertEqual(countdown(8), "<1m")
        self.assertEqual(countdown(3899), "1h 04m")
        self.assertEqual(countdown(174000), "2d 0h")
        self.assertEqual(countdown(0), "Due")


if __name__ == "__main__":
    unittest.main()
