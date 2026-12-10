import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from sabbath_mode import hebcal, oauth, schedule

FIX = Path(__file__).parent / "fixtures"
ON = dt.timedelta(minutes=30)
OFF = dt.timedelta(minutes=10)
HORIZON = dt.timedelta(days=21)


def load(name):
    return json.loads((FIX / name).read_text())


def t(s):
    return dt.datetime.fromisoformat(s)


class WindowTests(unittest.TestCase):
    def test_pesach_into_shabbos_is_one_window(self):
        wins = hebcal.windows(load("hebcal_pesach_5787.json"))
        pesach = [w for w in wins if "Pesach I" in w.holidays][0]
        # Wed Apr 21 erev Pesach -> Motzei Shabbos Apr 24: no break in between
        self.assertEqual(pesach.start.date(), dt.date(2027, 4, 21))
        self.assertEqual(pesach.end.date(), dt.date(2027, 4, 24))
        self.assertEqual(len(pesach.candle_times), 3)  # night 1, night 2, Shabbos
        self.assertIn("Shabbos", pesach.label)

    def test_shavuot_into_shabbos(self):
        wins = hebcal.windows(load("hebcal_shavuot_5787.json"))
        self.assertEqual(len(wins), 1)
        w = wins[0]
        self.assertEqual((w.start.date(), w.end.date()), (dt.date(2027, 6, 10), dt.date(2027, 6, 12)))
        self.assertEqual(w.holidays, ["Shavuot I", "Shavuot II"])

    def test_tishrei(self):
        wins = hebcal.windows(load("hebcal_tishrei_5788.json"))
        spans = [(w.start.date() if w.start else None, w.end.date()) for w in wins]
        self.assertIn((dt.date(2027, 10, 1), dt.date(2027, 10, 3)), spans)    # Rosh Hashana
        self.assertIn((dt.date(2027, 10, 10), dt.date(2027, 10, 11)), spans)  # Yom Kippur
        self.assertIn((dt.date(2027, 10, 15), dt.date(2027, 10, 17)), spans)  # Sukkot (Fri-Sun)
        self.assertIn((dt.date(2027, 10, 22), dt.date(2027, 10, 24)), spans)  # Shmini Atzeret/Simchat Torah
        # First item is a Havdalah whose candle lighting is before the data range
        self.assertIsNone(wins[0].start)

    def test_plain_shabbos(self):
        wins = hebcal.windows(load("hebcal_dec_2026.json"))
        w = [w for w in wins if w.start and w.start.date() == dt.date(2026, 12, 11)][0]
        self.assertEqual(w.end.date(), dt.date(2026, 12, 12))
        self.assertEqual(w.label, "Shabbos")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.wins = hebcal.windows(load("hebcal_pesach_5787.json"))

    def test_schedules_on_and_off_with_offsets(self):
        plan = schedule.build(self.wins, t("2027-04-19T10:00:00-04:00"), ON, OFF, HORIZON)
        self.assertIsNone(plan.inside)
        first_on, first_off = plan.events[0], plan.events[1]
        w = first_on.window
        self.assertEqual(first_on.action, "on")
        self.assertEqual(first_on.when, w.start - ON)
        self.assertEqual(first_off.action, "off")
        self.assertEqual(first_off.when, w.end + OFF)
        # no event is ever inside a window
        for ev in plan.events:
            for win in self.wins:
                if win.start:
                    self.assertFalse(win.start < ev.when < win.end, ev.describe())

    def test_inside_window_schedules_nothing(self):
        plan = schedule.build(self.wins, t("2027-04-22T12:00:00-04:00"), ON, OFF, HORIZON)
        self.assertIsNotNone(plan.inside)
        self.assertEqual(plan.events, [])

    def test_between_on_time_and_candle_lighting_turns_on_now(self):
        w = [w for w in self.wins if "Pesach I" in w.holidays][0]
        plan = schedule.build(self.wins, w.start - dt.timedelta(minutes=10), ON, OFF, HORIZON)
        self.assertIs(plan.turn_on_now, w)
        self.assertEqual(plan.events[0].action, "off")

    def test_horizon(self):
        plan = schedule.build(self.wins, t("2027-04-15T10:00:00-04:00"), ON, OFF, dt.timedelta(days=3))
        self.assertEqual({ev.window.start.date() for ev in plan.events}, {dt.date(2027, 4, 16)})


class WatchTests(unittest.TestCase):
    """Dec 11 2026 NYC: candles 4:10 PM Fri, Havdalah 5:14 PM Sat."""

    def setUp(self):
        self.wins = hebcal.windows(load("hebcal_dec_2026.json"))

    def exp(self, now):
        return schedule.expected(self.wins, t(now), on_offset=dt.timedelta(minutes=60),
                                 off_offset=dt.timedelta(minutes=3), after=dt.timedelta(minutes=60))

    def test_before_on_time_is_idle(self):
        self.assertIsNone(self.exp("2026-12-11T15:00:00-05:00").state)

    def test_from_on_time_through_shabbos_expects_on(self):
        for now in ("2026-12-11T15:10:00-05:00", "2026-12-11T16:30:00-05:00", "2026-12-12T12:00:00-05:00"):
            e = self.exp(now)
            self.assertEqual((e.state, e.defer), ("on", False), now)
        self.assertEqual(self.exp("2026-12-12T12:00:00-05:00").off_at, t("2026-12-12T17:17:00-05:00"))

    def test_defers_to_the_off_timer_just_before_it_fires(self):
        e = self.exp("2026-12-12T17:15:00-05:00")
        self.assertEqual((e.state, e.defer), ("on", True))

    def test_expects_off_for_an_hour_after(self):
        self.assertEqual(self.exp("2026-12-12T17:30:00-05:00").state, "off")
        self.assertEqual(self.exp("2026-12-12T18:16:00-05:00").state, "off")
        self.assertIsNone(self.exp("2026-12-12T18:18:00-05:00").state)

    def test_multi_day_yom_tov_stays_on_between_days(self):
        wins = hebcal.windows(load("hebcal_pesach_5787.json"))
        e = schedule.expected(wins, t("2027-04-22T23:00:00-04:00"), on_offset=ON, off_offset=OFF,
                              after=dt.timedelta(minutes=60))
        self.assertEqual(e.state, "on")
        self.assertIn("Pesach I", e.window.holidays)


class OAuthTests(unittest.TestCase):
    def test_parse_redirect(self):
        url = "https://httpbin.org/get?code=abc123&state=xyz"
        self.assertEqual(oauth.parse_redirect(url, "xyz"), "abc123")
        self.assertEqual(oauth.parse_redirect("abc123", "xyz"), "abc123")
        with self.assertRaises(oauth.AuthError):
            oauth.parse_redirect(url, "other")

    def test_cli_client_has_no_basic_auth(self):
        d = oauth.TokenData(oauth.CLI_CLIENT_ID, "", oauth.CLI_REDIRECT_URI, token_url=oauth.CLI_REFRESH_URL)
        self.assertEqual(oauth._auth_headers(d), {})
        d2 = oauth.TokenData("id", "secret", "https://x")
        self.assertTrue(oauth._auth_headers(d2)["Authorization"].startswith("Basic "))

    def test_pkce_and_import(self):
        v, c = oauth.pkce_pair()
        self.assertIn(c, oauth.cli_authorize_url(c))
        with tempfile.TemporaryDirectory() as d:
            cli = Path(d) / "credentials.json"
            cli.write_text(json.dumps({"default:api.smartthings.com": {
                "accessToken": "a", "refreshToken": "r", "expires": "2030-01-01T00:00:00.000Z", "scope": "controller:stCli"}}))
            tok = Path(d) / "token.json"
            data = oauth.import_cli_credentials(tok, cli)
            self.assertEqual((data.refresh_token, data.token_url), ("r", oauth.CLI_REFRESH_URL))
            self.assertEqual(tok.stat().st_mode & 0o777, 0o600)

    def test_token_file_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "token.json"
            oauth.save_tokens(p, oauth.TokenData("id", "secret", "https://x", refresh_token="r"))
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual(oauth.load_tokens(p).refresh_token, "r")


if __name__ == "__main__":
    unittest.main()
