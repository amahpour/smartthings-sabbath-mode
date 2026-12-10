# smartthings-sabbath-mode

Turns a Samsung SmartThings refrigerator's **Sabbath mode** on before Shabbos and Yom Tov and off afterward. It runs on any always-on Linux box.

- Candle-lighting and Havdalah times come from the [Hebcal API](https://www.hebcal.com/home/developer-apis) for your location.
- Yom Tov is handled, including multi-day chagim that run into Shabbos. Pesach from Wednesday night to Motzei Shabbos is **one** continuous on-period.
- Everything is set up **before** Shabbos/Yom Tov starts. A weekly planner writes one-shot systemd timers. If the planner runs mid-Shabbos, it changes nothing.
- Each command is verified: the tool sends `samsungce.sabbathMode` `on`/`off` and then reads the status back.
- Authentication is a SmartThings OAuth app that you create yourself. The refresh token is rotated on every run and stored locally with `chmod 600`.
- Python 3.9+, standard library only, MIT license.

> SmartThings Routines can't set Sabbath mode, and personal access tokens (PATs) now expire after 24 hours. That is why this tool uses OAuth.

Works with any SmartThings device that exposes the `samsungce.sabbathMode` capability. It was tested on a Samsung Bespoke AI refrigerator. Run `sabbath-mode devices` to see whether yours has it.

*Halachic note:* this is a convenience tool, not a psak. Ask your rav how you should use Sabbath mode and timers.

---

## 1. How it signs in (no paid plan needed)

Since November 2026, SmartThings charges $4.99/month for the Developer Plan, which you need to create your own OAuth ("API Access") app. Personal access tokens are free but expire after 24 hours.

The default sign-in avoids both. `sabbath-mode login` signs in the same way Samsung's own [SmartThings CLI](https://github.com/SmartThingsCommunity/smartthings-cli) does: it uses the CLI's public OAuth client with PKCE, so you need no app and no secret.

You get a 24-hour access token plus a refresh token. Every run trades the refresh token for a fresh pair, so the login renews itself indefinitely. It just has to be used at least every few weeks, and the weekly planner takes care of that.

*Caveat:* this relies on the CLI's sign-in, which Samsung could change. If it stops working, use your own OAuth app (below) or a paid plan.

## 2. Install (Linux)

```bash
git clone https://github.com/amahpour/smartthings-sabbath-mode.git
cd smartthings-sabbath-mode
python3 -m pip install --user .        # installs the `sabbath-mode` command in ~/.local/bin
mkdir -p ~/.config/sabbath-mode
cp config.example.toml ~/.config/sabbath-mode/config.toml
```

Edit `~/.config/sabbath-mode/config.toml` and set your `zip` (US) or `geonameid`, then choose your times. TOML needs Python 3.11+; on 3.9 or 3.10, run `pip install tomli` or use `config.example.ini` instead. The settings are the same.

### Choosing your times

| You want | Setting |
|---|---|
| On an hour before candle lighting, so you can check the fridge by hand | `on_offset_minutes = 60` |
| Shabbos ends at Rabbeinu Tam (72 minutes after sunset) | `havdalah_minutes = 72` |
| Off right at that time | `off_offset_minutes = 0` |
| Off a few minutes later, to be makpid (e.g. 75 min after sunset) | `havdalah_minutes = 72` + `off_offset_minutes = 3` |
| Shabbos ends at tzeit (8.5°), Hebcal's default | leave `havdalah_minutes` out |

For example: on an hour before candle lighting, off 75 minutes after sunset (Rabbeinu Tam plus 3 minutes):

```toml
[location]
zip = "11230"
havdalah_minutes = 72

[schedule]
on_offset_minutes = 60
off_offset_minutes = 3
```

The same settings apply to Yom Tov. The Havdalah time after a chag also uses `havdalah_minutes`.

## 3. Sign in (one time)

```bash
sabbath-mode login
```

1. Open the printed URL in any browser and sign in to Samsung yourself.
2. Samsung redirects to `http://localhost:61973/finish?code=...`. If the tool runs on a headless server, that page won't load, and that's expected.
3. Copy the full address from the address bar and paste it back.

The login is saved to `~/.config/sabbath-mode/token.json` with mode `600`. Run `sabbath-mode devices` to find the fridge's `deviceId` and put it in the config.

**Already signed in with the SmartThings CLI?** You can take over that login instead:

```bash
sabbath-mode import-cli ~/.config/@smartthings/cli/credentials.json
```

On macOS the file is `~/Library/Application Support/@smartthings/cli/credentials.json`. Copy it to the server first. Refresh tokens are single-use, so the CLI on the source machine will ask you to log in again afterward.

### If the login ever dies

`status`, or the logs, will say `run sabbath-mode setup again`. This happens if the box was off for over a month, or if Samsung revokes the login. Run `sabbath-mode login` again.

### Alternative: your own OAuth app (needs the paid Developer Plan)

1. Run `smartthings smartapps:create`. This is the CLI 3.x command; older releases call it `apps:create`.
2. It creates an *API Access* app. Give it the scopes `r:devices:*` and `x:devices:*`, and the redirect URI `https://httpbin.org/get`.
3. Save the Client ID and Client Secret.
4. Run `sabbath-mode setup`. It prompts for both and stores a refresh token the same way.

### Quick testing only

Create a personal access token at <https://account.smartthings.com/tokens> and export it as `SMARTTHINGS_ACCESS_TOKEN`. It expires after 24 hours.

## 4. Check it

```bash
sabbath-mode status            # device, current Sabbath mode, token age, scheduled timers
sabbath-mode plan --dry-run    # upcoming on/off times; writes nothing, sends nothing
sabbath-mode set on --dry-run  # what a command would do
```

Example `plan --dry-run`:

```
Location: New York, NY 10001   now: Thu 2026-12-10 10:25 AM EST
Offsets: on 30 min before candle lighting, off 10 min after Havdalah

  ON  Fri 2026-12-11 3:40 PM EST  (candle lighting Fri Dec 11 4:10 PM; Shabbos)
  OFF Sat 2026-12-12 5:24 PM EST  (Havdalah Sat Dec 12 5:14 PM; Shabbos)
```

## 5. Schedule it (systemd user timers)

```bash
sudo loginctl enable-linger "$USER"      # lets user timers run while you're logged out
cp systemd/sabbath-mode-plan.* systemd/sabbath-mode-watch.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now sabbath-mode-plan.timer sabbath-mode-watch.timer
sabbath-mode plan                        # first run now, instead of waiting for Monday
systemctl --user list-timers 'sabbath-mode-*'
```

How it works:

- `sabbath-mode-plan.timer` runs every **Monday at 10:00**. It fetches the next 21 days of times and writes one pair of units per event, e.g. `sabbath-mode-20261211-1556-on.timer` and `.service`. It also removes timers for events that are no longer in the plan.
- Each event timer uses `OnCalendar` in UTC with `Persistent=true`. If the box was down when a timer was due, the timer fires at boot.
- Each command is passed `--not-after`. A late "on" is skipped once the window has ended, and a late "off" is skipped after 12 hours. A reboot can never flip the fridge at the wrong time.
- If the planner runs when the on-time has passed but candle lighting hasn't, it turns Sabbath mode on immediately. If candle lighting has already passed, it does nothing at all.
- Failed commands (network, 5xx) are retried 5 times, 60 seconds apart.

### Watchdog (failsafe)

Once Sabbath mode is on, you can't fix it by hand if something turns it off. So `sabbath-mode-watch.timer` runs `sabbath-mode watch` on the hour and half hour:

- From the on-time until the off-time it reads the fridge. If Sabbath mode is not **on**, it turns it back on and verifies.
- For `watch_after_minutes` (default 60) after the off-time it checks that it is **off**, and turns it off if not.
- The rest of the week it exits immediately without contacting SmartThings.
- In the 5 minutes before the off-time it does nothing, so it can never race the scheduled off command.
- Hebcal times come from a daily cache, so a Hebcal outage on Shabbos doesn't stop it.
- Every check is logged to `~/.local/state/sabbath-mode/watch.json` and shown on the status page. Corrections also appear under "Recent commands" as `on (watchdog)` / `off (watchdog)`.

```bash
sabbath-mode watch --dry-run                              # what it would do right now
sabbath-mode watch --dry-run --now 2026-12-12T12:00:00-08:00   # ...or at any time
```

Logs:

```bash
journalctl --user -u 'sabbath-mode-*' --since -7d
journalctl --user -u sabbath-mode-watch --since -2d      # watchdog only
```

To run system-wide instead, set `systemd_scope = system` and `unit_dir = /etc/systemd/system`, and run the tool as root.

## Status page

A small, read-only web page shows:

- the fridge's current Sabbath mode
- your settings
- the last weekly plan run and recent on/off commands with their results
- the watchdog's last run and its checks during Shabbos/Yom Tov
- every Shabbos and Yom Tov for the next 12 months, with the on/off times and whether a timer is set
- a month-by-month calendar of the Hebcal candle-lighting and Havdalah times

```bash
sabbath-mode web                         # http://127.0.0.1:8765/
sabbath-mode web --host 0.0.0.0          # reachable from your LAN / Tailscale
cp systemd/sabbath-mode-web.service ~/.config/systemd/user/
systemctl --user enable --now sabbath-mode-web.service
```

The page caches 12 months of Hebcal times and refreshes them daily. It never sends commands or changes timers. `GET /api` returns the same data as JSON.

## Configuration reference

See [`config.example.toml`](config.example.toml) (or [`config.example.ini`](config.example.ini)). Every key can also be set as an environment variable `SABBATH_MODE_<KEY>`, for example `SABBATH_MODE_ZIP=11230` or `SABBATH_MODE_DEVICE_ID=...`. Set `SABBATH_MODE_CONFIG` to use a different config file (`.toml` or `.ini`).

| Key | Default | Meaning |
|---|---|---|
| `device_id` | (none) | SmartThings device ID of the fridge |
| `zip` / `geonameid` | (none) | Location for Hebcal (set one) |
| `candle_minutes` | 18 | Candle lighting, minutes before sunset |
| `havdalah_minutes` | blank | Blank = tzeit (8.5°); or fixed minutes after sunset (50, 72, ...) |
| `israel` | false | Israel holiday schedule |
| `on_offset_minutes` | 30 | On this long before candle lighting |
| `off_offset_minutes` | 10 | Off this long after Havdalah |
| `horizon_days` | 21 | How far ahead to write timers |
| `watch_after_minutes` | 60 | Watchdog keeps checking it's off this long after the off-time |
| `token_file` | `~/.config/sabbath-mode/token.json` | OAuth tokens + client credentials (mode 600) |

## Security

- The repo contains **no** secrets, device IDs or locations. `token.json`, `config.toml` and `config.ini` are git-ignored, and both live in `~/.config/sabbath-mode/`, outside the checkout.
- The token file is written atomically with mode `600`. The tool tightens the mode if it finds the file readable by anyone else.
- The OAuth scopes are limited to `r:devices:*` and `x:devices:*`.

## Development

```bash
python3 -m unittest discover -s tests -v
```

The tests use saved Hebcal responses for a neutral location (New York): Pesach running into Shabbos, Shavuot running into Shabbos, Tishrei, and a plain December Shabbos.

## Prior art

[dotanshai/SmartThings `shabbat-switch`](https://github.com/dotanshai/SmartThings) runs the same idea as a cloud Schema Connector on AWS Lambda. This project is an independent implementation meant to run on your own server.
