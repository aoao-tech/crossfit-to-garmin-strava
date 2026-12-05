# Plan: infrastructure ready for a third box

**Working style:** agile. Phase A (discovery) is done; this version is adjusted to what it found.
One open test (see "Open questions") decides the last details before building.

## Context (why)

- A Garmin HIIT workout has no location, so the sync only knows which box you trained at from **your booking**.
- Today's rule in `arbox_sync/sync.py` → `resolve_wod()`: "booked at Arbox → Arbox WOD, else → Even Yehuda WOD".
  It only works because there are exactly two boxes.
- With a third box, "not booked at Arbox" no longer says where you were → a silently wrong WOD on Garmin/Strava.
- Arbox has WOD + bookings in one API (`ArboxClient.get_wod`, `ArboxClient.is_registered`). Even Yehuda splits
  them: the WOD on its website (`CrossFitEyClient.get_wod`, built), the bookings in its Boostapp app (found in Phase A).

## What Phase A found (2026-12-05)

- The Even Yehuda app is a thin shell around a website: `app.boostapp.co.il/<box>/`. No certificate pinning,
  no app attestation, so its traffic was readable through HTTP Toolkit.
- Login: `loginController.php` (SMS code, or username + password) → a website session.
- **Booking check = one call:** `POST /controllerAction/OrderClasses.php` with
  `{"getUrl": "<box code>", "action": "getClassesData", "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD", "sessionRequire": true}`.
  Each class in the reply has `isClientRegistered` (true when you booked it), `registrationStatus` (1 = booked)
  and `registerationText` (`"class_booked"`).
- Verified on real data: tomorrow's 09:00 CrossFit class came back `isClientRegistered: true`, every other
  class `false`.
- **No history:** the app shows today and later only. A booking can only be checked **on the same day**.

## 1. The plan

1. ~~Capture Even Yehuda's booking app~~ — done.
2. **Run daily** at 22:17 instead of every 2 days, so each day's booking is checked while it's still visible.
   Garmin first: no HIIT that day → no booking check at all.
3. One "box" shape answering: *what was the WOD?* and *did you book here?* (yes / no / can't tell).
   Even Yehuda can only answer for **today**; for older days it answers "can't tell".
4. The rule:
   - exactly one box says "booked" → use it
   - none says "booked" → the **default box** = a **placeholder** for a future third box that will have WODs
     only (no schedule). Until it exists the placeholder is empty → write nothing.
   - two or more say "booked" → write nothing, report it
5. Onboarding checklist for adding the third box later. Infrastructure only, not the full third-box solution.

## 2. Goal + success criteria

**Goal:** adding a box = its two small readers + one entry, with no change to the core sync logic.
- [x] Even Yehuda booking check works on a real day (Dec 6, 09:00 → booked)
- [ ] The 22:17 run still sees that day's booking after the class is over (see Open questions)
- [ ] Training days map to the one booked box, or to the default placeholder, never a guess
- [ ] Unclear days write nothing and appear in the run summary
- [ ] No change for Arbox days: all tests pass, 30-day dry run matches today's results for them
- [ ] README "Adding a box" checklist

## 3. From plan to goal

**Phase A — Even Yehuda booking app (discovery)** — done, except:
1. Document the calls in `api/API_NOTES.md`, with made-up example data only.
2. Find out how long the Boostapp login lasts.
3. The evening test from "Open questions".

**Phase B — the box list** — built 2026-12-05 (not committed yet)
1. ~~Switch to a daily run~~ — done 2026-12-05: cron-job.org set to `17 22 * * *` (by you), `sync.yml`
   backup daily at `47 20 * * *` UTC (not pushed yet).
2. One box shape: `get_wod(day)` + `was_booked(day)` → True / False / None ("can't tell").
3. Wrap Arbox (`arbox_client.py`: `get_wod`, `is_registered` / `registration_found`) and Even Yehuda
   (`crossfitey_client.py` + a new booking reader for `getClassesData`, answering only for today).
4. Replace `resolve_wod` in `sync.py` with the general rule; a failed check = "can't tell", never "not booked".
   Keep `WodResolver` (one WOD lookup per day), `has_sync_marker` / `SYNC_FOOTER`, Garmin and Strava writing as is.
5. Third box = empty placeholder only: no code that fetches anything, no fake boxes in tests.
   Tests cover the two real boxes with fake network replies, like `tests/test_box_detection.py` does today.
6. No changes to box settings in config for now; the box list lives in code.

**Phase C — onboarding kit (next):** README "Adding a box" checklist + a copyable template for a new box.

**Phase D — check and ship (agile):** tests, local 30-day dry run compared with today's results, cloud dry run,
push, then watch the first daily runs.

## 4. What to avoid

- Guessing: missing or conflicting data → write nothing.
- Treating "check failed" as "not booked".
- More than one default box.
- Breaking what works: dry run before any real write.
- Personal data in the repo, ever: made-up examples only (no real box codes, client IDs or names); the pre-commit
  hook on; personal files out of the project folder.
- APKs from random mirror sites — absolutely not.
- Fighting app attestation: stop if it's there.
- Hammering the services: booking checks only on training days, only for today.
- Over-engineering: a simple list in code, no plugin system.

## Decided

- Third box: none specific yet → placeholder.
- Default box: the placeholder.
- Run daily at 22:17, booking checks for the same day only.

## Open questions

1. **Does a finished class still show as booked at 22:17?** Test: on Dec 6 in the evening, check whether the
   09:00 class still comes back `isClientRegistered: true`. If it disappears, check Even Yehuda earlier in the
   day, or save tomorrow's booking during the run the night before.
2. ~~A new login to store~~ — done 2026-12-05: logging in sets a `login_<hash>` cookie valid **1 year**
   (`HttpOnly`, set by `ajax.php` after the SMS code). That cookie alone (no other cookies, no page load) is
   enough for `getClassesData`; `getUrl` is the box's code from `Home.php?GetUrl=...`. Saved as the GitHub
   secret `BOOSTAPP_SESSION` (the single `name=value` cookie line). Expires around 2027-12-05.
3. **Days the daily run misses:** for those, Even Yehuda can't tell anymore, so with the empty default they get
   nothing written (Arbox days are unaffected). OK, or prefer something else?

## Verification

- Phase A: Dec 6 09:00 → booked (done); evening re-check on Dec 6.
- Phase B–D: `pytest` green; 30-day dry run matches today's for Arbox days; cloud dry run green; first daily
  runs green.
