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

## 1. Create your SmartThings OAuth app (one time)

You need a **Client ID** and **Client Secret** from an OAuth app registered to your own Samsung account. Nobody else should create these for you, and they never go in this repo.

### Option A: SmartThings CLI

1. Install the CLI with `brew install smartthingscommunity/smartthings/smartthings` or `npm install -g @smartthings/cli`.
2. Run:

   ```bash
   smartthings smartapps:create
   ```

   This is the CLI 3.x command. Older 1.x releases call it `smartthings apps:create`. The first run opens a browser so you can sign in to Samsung.
3. Answer the prompts:
   - **App type:** in CLI 3.x it creates an *API Access* app (called `OAuth-In App` in older releases)
   - **Display name / description:** anything, e.g. `Sabbath mode scheduler`
   - **Icon / target URL:** leave blank
   - **Scopes:** `r:devices:*` and `x:devices:*` (read devices, and send commands to them)
   - **Redirect URI:** `https://httpbin.org/get`. This is the default. See the note below.
4. The CLI prints an **OAuth Client Id** and **OAuth Client Secret**. Copy both now: **the secret is shown only once.** If you lose it, run `smartthings smartapps:oauth:generate <appId>` to get a new one (older CLI: `apps:oauth:generate`). That command also invalidates the old secret.

### Option B: Developer Workspace / Console

Go to <https://developer.smartthings.com/workspace> and create an **API Access** / **OAuth** app (the console may label this *Service Integrations*). Use the same scopes and redirect URI as above, then save the Client ID and Client Secret.

**About the redirect URI:** after you approve access, Samsung sends your browser to the redirect URI with a one-time `?code=...`. `https://httpbin.org/get` just displays the URL, so you can copy it from the address bar. The code is useless without your client secret and expires within minutes. If your app accepts `http://localhost:8765/callback`, pass that to `setup --redirect-uri` instead. `setup` will then catch the code itself, as long as the browser runs on the same machine.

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

## 3. Authorize (one time)

```bash
sabbath-mode setup
```

1. Paste your Client ID.
2. Paste your Client Secret. It is read with hidden input.
3. Open the printed URL and sign in to Samsung yourself. Choose the location that has your fridge, then approve.
4. Copy the full redirected URL (it contains `code=`) and paste it back.

The access token, the refresh token and your client credentials are saved to `~/.config/sabbath-mode/token.json` with mode `600`. `setup` then lists your Sabbath-capable devices. Put the fridge's `deviceId` in the config as `device_id`.

Every later run exchanges the refresh token at `https://api.smartthings.com/oauth/token` (`grant_type=refresh_token`) and immediately saves the rotated pair. SmartThings refresh tokens are single-use and expire after about 30 days without use. The weekly planner refreshes them, so they stay alive. If the box is off for over a month, run `sabbath-mode setup` again.

### Generating a new token later

- **Refresh token expired or rejected** (logs say `run sabbath-mode setup again`): run `sabbath-mode setup` with the same Client ID and secret.
- **Lost the client secret:** run `smartthings smartapps:oauth:generate <appId>` (find the appId with `smartthings smartapps`), then run `sabbath-mode setup`.
- **Quick one-off testing only:** create a personal access token at <https://account.smartthings.com/tokens> with the *Devices* scopes (list, see, control). Export it as `SMARTTHINGS_ACCESS_TOKEN`; it overrides OAuth for that shell. PATs expire after 24 hours, so never use one for the schedule.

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
cp systemd/sabbath-mode-plan.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now sabbath-mode-plan.timer
sabbath-mode plan                        # first run now, instead of waiting for Monday
systemctl --user list-timers 'sabbath-mode-*'
```

How it works:

- `sabbath-mode-plan.timer` runs every **Monday at 10:00**. It fetches the next 21 days of times and writes one pair of units per event, e.g. `sabbath-mode-20261211-1556-on.timer` and `.service`. It also removes timers for events that are no longer in the plan.
- Each event timer uses `OnCalendar` in UTC with `Persistent=true`. If the box was down when a timer was due, the timer fires at boot.
- Each command is passed `--not-after`. A late "on" is skipped once the window has ended, and a late "off" is skipped after 12 hours. A reboot can never flip the fridge at the wrong time.
- If the planner runs when the on-time has passed but candle lighting hasn't, it turns Sabbath mode on immediately. If candle lighting has already passed, it does nothing at all.
- Failed commands (network, 5xx) are retried 5 times, 60 seconds apart.

Logs:

```bash
journalctl --user -u 'sabbath-mode-*' --since -7d
```

To run system-wide instead, set `systemd_scope = system` and `unit_dir = /etc/systemd/system`, and run the tool as root.

## Status page

A small, read-only web page shows:

- the fridge's current Sabbath mode
- your settings
- the last weekly plan run and recent on/off commands with their results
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
