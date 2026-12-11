# crossfit-to-garmin-strava

Automatically puts your CrossFit box's workout of the day (WOD) into your **Garmin Connect** activity, and optionally into the same activity on **Strava** (see [Strava](#strava-optional)). It reads the WOD from **Arbox**, and if you train at a second box too, it works out which box each session belongs to and uses that box's WOD (see [Two boxes](#two-boxes)).

You record your class on your Garmin watch as a HIIT activity. Later, this tool finds that activity and sets:

- **Title:** `CrossFit WOD`
- **Description:** the full workout from your box, every section (warm-up, strength, metcon...), as your box published it,
  followed by a one-line footer:

  ```
  For more info: https://github.com/aoao-tech/crossfit-to-garmin-strava
  ```

Unofficial project. Not affiliated with, endorsed by, or supported by CrossFit, Arbox, Garmin or Strava. Use it with your own accounts only.
CrossFit is a registered trademark of CrossFit, LLC; Garmin and Strava are trademarks of their owners. They are named here only to describe what the tool works with.

## How it decides what to do

Garmin decides whether you trained. Your booking decides which box. That box fills in the WOD. For each day:

| On Garmin that day | What happens |
|---|---|
| No HIIT activity | Treated as a rest day. No box is contacted, not even for a booking check. Cardio activities are never touched. |
| Exactly one HIIT activity | It checks where you booked a class that day, then writes that box's WOD into it. |
| The class you booked is Strongman or Mobility | The activity type changes too (see [Class types](#class-types)). |
| Activity already synced (has the footer, or an older `[wod-sync]` one) | Skipped. It never edits the same activity twice. |
| You renamed it or wrote a description yourself | Skipped. Your own edits are never overwritten. |
| Training recorded but the box has no WOD that day | Nothing is changed. |
| No booking found, or the booking check failed | Nothing is changed (see [Two boxes](#two-boxes)). |

Only the title and description change. Your workout data (time, heart rate, etc.) is never touched.

## Class types

Not every class is a metcon. A long, low heart rate class would pull your HIIT averages down, so the
class you booked decides the activity type. You still record HIIT on the watch:

| Class you booked | Garmin activity type | Title |
|---|---|---|
| Name contains Strongman, סטרונגמן, Strength or כוח (e.g. אימון כוח) | Strength Training | the class name |
| Name contains Mobility, מוביליטי or ניידות (e.g. Core and Mobility) | Mobility | the class name |
| Anything else | stays HIIT (not a failure) | `CrossFit WOD` |

The words are found anywhere in the name and in any form: any case, with or without spaces,
hyphens or `&` ("Strong Man", "core-mobility"), with other words around them ("Mobility and Core",
"Strongman Workout"), in English or Hebrew. A word of 6 letters or more also matches with one
wrong, missing or extra letter ("mobiliti", "stongman"). Shorter words, like כוח, must match exactly.

The name comes from where you book: the Arbox schedule at the home box, the Boostapp app at the second
box (same day only, it has no history). The type changes in the same call that writes the WOD, and only
on an activity the sync hasn't touched yet. Strava's copy gets the same title, its sport type stays as
it is.

If the box posted no WOD for a Strongman or Mobility class, the activity still gets its type and the
class name as its title, with no workout text. Any other class with no WOD is left as it is.

## Two boxes

You might train at two different boxes, each with its own daily workout — say your home box on
Arbox and a second box on another platform. This tool handles both and figures out, on its own,
which box each session came from.

The catch: a Garmin HIIT activity saves no location, so the tool can't tell the boxes apart from
the workout data itself. What it *can* check is whether you **booked a class** that day — you book
in the box's app before every session. So for each day you recorded a HIIT on Garmin, it asks
every box "did you book here?" and each answers yes, no, or "can't tell":

| Answers | What happens |
|---|---|
| One box says yes | That box's WOD is written. |
| No box says yes | Nothing is written (counted as `no_box`), and the run fails so GitHub emails you, with a line saying what each box answered. HIIT is only recorded for CrossFit, so this usually means a login expired. |

It never guesses: a booking check that fails counts as "can't tell", never as "no".

**The second box's bookings live in a Boostapp app**, which only shows today and later. That's why
the sync runs **every day**, checking the same day's booking in the evening. For an older day (for
example, a day a run missed) the second box can only say "can't tell", so a training day with no
Arbox booking gets nothing written. You can add that WOD yourself.

The second box needs both of its logins: `crossfitey login` for its WOD and `boostapp login` for its
bookings. Without the booking login it can never say "yes", so its WOD is never used.

If you only set up Arbox, none of this applies: every training day just uses Arbox.

## Strava (optional)

Your watch's recording reaches Strava through Garmin's usual connection to Strava, so the same
workout appears there under a default name like "Evening HIIT". The **WOD text** is a different
story: Strava doesn't get it from Garmin. If you set up Strava, the tool writes the WOD there
itself, straight from your box, exactly as it does for Garmin:

1. For each training day, the WOD is worked out **once** (from the right box, as above).
2. It's written to Garmin, and separately to the Strava activity that **started at the same time**
   as the Garmin one (that's how the tool finds the same workout on both).
3. Strava follows the same rules on its own: skipped if it's already synced, or if you renamed it or
   wrote a description. If Strava hasn't received the activity yet, a later run catches it.

A Strava problem never stops the Garmin sync.

**Why it uses the website.** Strava's app requires Google Play Integrity (a check that the app runs
unmodified on a real phone), so a script can't use the app's API. This tool makes the same calls the
strava.com website makes, with your browser's login. Strava's terms don't allow automating the
website, so this is at your own risk. The clean alternative is Strava's official API, but writing to
activities through it needs a paid Strava subscription.

**Logging in, about once a month.** Strava's "Remember me" login lasts 30 days and does not renew
itself:

1. Open strava.com in a private (Incognito) window and log in **with your email** (not Google),
   with **Remember me** ticked.
2. Press F12 → **Network** → reload the page → click the `training` row → **Request Headers** →
   right-click the `cookie:` value → **Copy value**.
3. Run `python -m arbox_sync strava login` and paste it (the prompt hides it). It keeps only the two
   "Remember me" cookies, saves them, and prints the date they expire.
4. Put the saved session file's contents in the `STRAVA_SESSION` secret.
5. Close the window **without logging out**: logging out would end that login.

Three days before the login expires, a run fails on purpose so GitHub emails you while Strava still
works. If you miss it, Strava is skipped until you log in again, and the next run fills in the days
you missed (within the lookback).

## When a run fails

Anything that fails is reported by **system and part**, and the rest of the run still happens (the
next day, the other destination). At the end the run fails with one line per problem, so GitHub
emails you. Each line is also a GitHub error line, shown at the top of the run page:

```
FAILED: Even Yehuda registration (the Boostapp booking app): checking which class you booked failed: Boostapp rejected the saved login. Log in to the box's app again, ...
FAILED: Even Yehuda workouts (the CrossFitEY WOD site): reading the WOD failed: CrossFitEY /week failed with HTTP 502
FAILED: Garmin: reading the day's activities failed: unexpected error (GarminConnectConnectionError) (3 times this run)
```

| System | Parts it can fail in |
|---|---|
| Garmin | logging in, reading the day's activities, writing the WOD into the activity, changing the activity type |
| Arbox | logging in, reading the WOD, checking which class you booked, reading the name of the class you booked |
| Even Yehuda workouts (the CrossFitEY WOD site) | reading the WOD |
| Even Yehuda registration (the Boostapp booking app) | checking which class you booked, reading the name of the class you booked |
| Strava | reading the day's activities, writing the WOD into the activity |
| Booking check | finding the class you booked (no box said yes, or more than one did) |

Exit code 2 means a login was rejected or expired (the line says how to log in again), 3 means the
Strava login expires soon, and 4 means anything else. Lines carry no dates, names, tokens or workout
text, and a library's own error message is never printed (only its type), because the logs are public.

## Requirements

- Python 3.12 or newer
- A Garmin Connect account
- An Arbox member account with a password (the app's "Log in with password" option)
- Optional: a second box with its WOD on the "Box WOD" platform and its bookings in a Boostapp
  app, if you sometimes train somewhere else (see [Two boxes](#two-boxes) above)
- Optional: a Strava account connected to Garmin (see [Strava](#strava-optional) above)

## One-time setup

```bash
git clone https://github.com/aoao-tech/crossfit-to-garmin-strava.git
cd crossfit-to-garmin-strava
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Log in to each service you use, once. You type your passwords, and only login tokens are kept, never the passwords:

```bash
python -m arbox_sync garmin login       # asks for email, password, and an MFA code if your account has one
python -m arbox_sync arbox login        # asks for email and password
python -m arbox_sync crossfitey login   # optional: only if you use a second box
python -m arbox_sync boostapp login     # optional: the second box's bookings (see below)
python -m arbox_sync strava login       # optional: only for Strava; paste your browser's cookie (see Strava)
```

**The second box's booking login, about once a year.** Its app logs in with an SMS code, so there
is no password to type here. Log in to the app once, then read two values from its traffic (as
described in [`api/API_NOTES.md`](api/API_NOTES.md)): the `login_...` cookie and the box code. Run
`python -m arbox_sync boostapp login` and paste them. It checks them and saves them. The login lasts
about a year. When it runs out, a run fails with a message telling you to do this again.

## Running it

Preview first. A dry run changes nothing:

```bash
python -m arbox_sync sync                 # last 5 days, dry run
python -m arbox_sync sync --apply         # last 5 days, writes to Garmin (and Strava if set up)
```

Options:

| Option | Meaning |
|---|---|
| `--date YYYY-MM-DD` | last day to process (default: today, Asia/Jerusalem time) |
| `--backfill N` | process N days ending at `--date` (default 5) |
| `--apply` | actually write to Garmin and Strava; without it nothing changes |

### Backfill

To fill in older sessions once, for example the last 30 days:

```bash
python -m arbox_sync sync --backfill 30            # check what it would do
python -m arbox_sync sync --backfill 30 --apply    # then do it
```

### Handy commands

```bash
python -m arbox_sync arbox wod --date 2026-11-22          # show a day's WOD as JSON
python -m arbox_sync garmin activities --date 2026-11-22  # list your Garmin activities that day
python -m arbox_sync garmin check                         # quick read-only Garmin login check
python -m arbox_sync strava activities --date 2026-11-22  # list your Strava activities that day
python -m arbox_sync boostapp booked                      # did you book at the second box today?
```

## Running on a schedule

The `sync` workflow runs in GitHub Actions **every day at 22:17** Israel time, processing the last 5 days each
time, so your computer can stay off. Daily, because the second box's bookings can only be checked on the same day. You can also start it by hand from the Actions tab, with an optional date,
number of days, and a "dry run" switch.

**Why an outside alarm clock.** GitHub's built-in scheduler is "best effort": on small repos it often runs hours late
or skips runs entirely. So the run is started by [cron-job.org](https://cron-job.org) (free), which calls GitHub's
"run this workflow" API on time. The workflow's own `schedule:` stays as a backup half an hour later. The sync never
writes an activity twice, so a doubled run is harmless, and the 5-day window catches up missed Arbox days.

To set it up for your own copy:

1. Create a fine-grained GitHub token: **only this repository**, permission **Actions: Read and write** (nothing
   else). This token can only start workflow runs: it can't read your code or your secrets.
2. On cron-job.org, create a cronjob:
   - **URL:** `https://api.github.com/repos/<you>/<repo>/actions/workflows/sync.yml/dispatches`
   - **Schedule:** custom, e.g. crontab `17 22 * * *`, time zone `Asia/Jerusalem`
   - **Advanced → Request method:** `POST`, **Request body:** `{"ref":"main"}`
   - **Headers:** `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`,
     `Authorization: Bearer <your token>`
3. Press **Test run** (use a normal browser; its anti-bot check can fail in embedded ones). **204** means it worked,
   and a new run appears in the Actions tab.

The workflow needs these secrets:

| Secret | What it is |
|---|---|
| `GARMIN_TOKENS` | the Garmin login tokens created by `garmin login` |
| `ARBOX_TOKEN` | the Arbox login token created by `arbox login` |
| `CROSSFITEY_SESSION` | optional: the second box's session created by `crossfitey login`, only if you use one |
| `BOOSTAPP_SESSION` | optional: the second box's booking login saved by `boostapp login` (renew yearly) |
| `STRAVA_SESSION` | optional: the Strava "Remember me" login saved by `strava login`, only for Strava (renew monthly) |
| `SECRETS_PAT` | a fine-grained GitHub token, limited to this repository with Secrets read/write, so the workflow can save logins that get refreshed |

The included `garmin-smoke` workflow is a manual, read-only check that the Garmin tokens work from GitHub.

If a login ever expires, the run fails with a clear message. Run the matching `login` command again and update that secret.
The Strava login also warns you a few days early (see [Strava](#strava-optional)).

## Privacy and safety

- Passwords are never saved. Only login tokens are kept.
- Workflow logs print counts only (for example `updated=1 no_training=2`), never names, IDs or workout text.
- Workflows run only on their schedule or when started by hand, never on pull requests, so outside code never gets your secrets.
- A pre-commit hook scans every commit for secrets and personal values.

## Customizing

Optional environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `SYNC_TIMEZONE` | `Asia/Jerusalem` | timezone used for "today" |
| `SYNC_LOOKBACK_DAYS` | `5` | default number of days per run |
| `SYNC_ACTIVITY_TYPES` | `hiit` | Garmin activity types that count as a class (cardio does not: it's kept for workouts outside the box) |
| `SYNC_CLASS_TYPES` | `strongman\|סטרונגמן\|strength\|כוח=strength_training,mobility\|מוביליטי\|ניידות=mobility` | A booked class whose name contains one of the words (any case, spacing or punctuation) gets that Garmin activity type |
| `SYNC_FALLBACK_TITLE` | `CrossFit WOD` | title written to the activity |
| `SYNC_PROJECT_URL` | this repo's URL | the link in the description footer (point it at your fork if you like) |
| `ARBOX_BOXES_ID` | `23` | your home Arbox box id (used to check registration) |
| `ARBOX_LOCATIONS_BOX_ID` | `6` | your home Arbox location id |
| `CROSSFITEY_TRACK` | `CROSSFIT` | which track to read from the second box |
| `STRAVA_RENEW_WARN_DAYS` | `3` | how many days before the Strava login expires a run fails to warn you |

## How it was built

None of the boxes or apps used here has a public API for members, so each part was built from the
calls the official app or website already makes, recorded once and cleaned of all personal data:

- **Arbox:** the app's requests, recorded from an Android emulator. Documented in
  [`api/API_NOTES.md`](api/API_NOTES.md) and [`api/arbox-openapi.yaml`](api/arbox-openapi.yaml)
  (generated with [mitmproxy2swagger](https://github.com/alufers/mitmproxy2swagger)).
- **Second box, WOD:** the "Box WOD" website's own calls (login and the week's workouts).
- **Second box, bookings:** one call of its Boostapp app, recorded from an Android emulator.
- **Strava:** three calls of the strava.com website (activity list, the page holding the security
  token, and saving an activity), recorded from a browser.
- **Garmin:** [python-garminconnect](https://github.com/cyberjunky/python-garminconnect).

Every recorded call is listed in [`api/API_NOTES.md`](api/API_NOTES.md), with made-up example data.

## Development

```bash
pytest          # all tests run offline; network access is blocked in tests
```

## License

MIT. See [LICENSE](LICENSE).
