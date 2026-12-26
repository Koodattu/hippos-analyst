# Collection and operations

Run commands from the repository root with Python 3.11+. No installation needed.
`--db` is a global option and must appear before the subcommand. The default is
`data/hippos.sqlite3`, excluded from Git.

The deployed [backfill policy](backfill.md) uses a single continuous worker
paced across 10,000 attempts per UTC day (8.64 seconds per slot). The CLI defaults
below remain available; historical run notes describe their settings at that time.

The deployed collector uses up to 200 of its existing daily slots for
[private pre-race Toto snapshots](toto.md) at 60, 30, 15 and 5 minutes
before scheduled starts. The optional manual pilot uses
`seed-toto` and `run-toto`.
It shares the same lock, request ledger and global stops, with a 60-second minimum
and 40-request Toto daily cap within the combined 200-request operating budget.
The regular `run` command continues to process only Hippos jobs.

## Small first run

```powershell
python -m hippos_analyst seed --from 2025-10-22 --to 2025-10-22
python -m hippos_analyst run --max-requests 3
python -m hippos_analyst status
python -m hippos_analyst calendar --from 2025-10-22 --to 2025-10-22
python -m hippos_analyst race --date 2025-10-22 --track H --number 1
```

`seed` is offline. The three-request sample imports a calendar, a meeting's race
list and its first queued race field. It intentionally leaves the other race fields
queued. Calling `run` again resumes. Repeating `seed` does not requeue completed work
unless `--refresh` is specified. A seed command accepts up to 366 days.

## Collection limits

- One worker per database; only validated public Hippos racing paths are allowed.
- Default 15 seconds between request starts, including across runs. Minimum 10.
- Default maximum 25 requests per run; default 500 per UTC day, persisted in SQLite.
  Both budgets can be lowered; per-run requests cannot exceed 500 and the Hippos
  daily budget cannot exceed 2,000. Use one database for the
  provider so the ledger includes all normal collection work.
- These are project-selected conservative limits, **not Hippos-approved limits**.
- No automatic redirect following, cookies, login, proxy rotation or bypass of blocks.
- Timeout 30 seconds, response cap 8 MiB, expected JSON content type.
- HTTP 401/403/429 or redirects persistently pause collection. `Retry-After` is
  retained and `resume` refuses to clear the stop before it expires.
- Network failures, 408 and 5xx stop the current run and defer retry, beginning at
  one minute with exponential backoff. The cooldown is service-wide, persisted in
  `control.paused_until`, and blocks every queued path across restarts. Server
  retry delays take precedence. A run attempted before expiry exits with code 2
  without reserving or sending a request. Timed cooldowns expire without `resume`;
  five consecutive transient failures instead require an explicit persistent-stop
  recovery after investigation.
- After a runner list returns HTTP 500, another due job in the same queue gets
  priority once the cooldown expires. No extra requests are made to test availability.
  See [isolated race failures](#isolated-race-failures) for the retry limit.
- HTTP 404/410 mark a job failed and stop that run, rather than interpreting a missing
  endpoint as a successfully collected empty race. Other unexpected statuses pause.
- Schema errors pause the collector except for [isolated race failures](#isolated-race-failures).
  Existing normalized data stays intact. Failed
  jobs require a deliberate retry after fixing the cause.
  Scratch indicators are required JSON booleans. Supplied cancellation, result,
  monte, Finnish-track, publication, and gallop flags must also be booleans;
  string/numeric/null substitutes are rejected. Optional flags may be omitted.
  Participant numbers must be integer or digit-string identities, never booleans
  or fractional values. Result-code strings, including ties, remain unchanged.

The [API research](api-research.md) records the robots restriction and the owner's
decision to proceed privately. No provider approval is claimed. If Hippos asks us
to stop, use `pause`, leave it paused, and resolve the request before further access.

```powershell
python -m hippos_analyst pause --reason "Provider requested a stop"
```

Pause is checked before each request and during rate-limit waits. An in-flight
request may finish. Ctrl+C also stops a bounded run with its queue intact.

After investigating a temporary problem, these are explicit recovery commands:

```powershell
python -m hippos_analyst retry '/race/2025-10-22/H/start/1'
python -m hippos_analyst resume
```

`retry` only changes a failed job, does not clear a stop and sends no request.
Never automatically resume access refusals or provider objections.

## Isolated race failures

The collector stops automatic retries for a Hippos runner list when its last
three or more attempts in a row returned HTTP 500 and a different runner list
was successfully saved since the streak began. The request ledger supplies both
checks. A successful refresh ends the streak. Lifetime attempts alone never
qualify a job. An older pending job can qualify before another request, even
when its individual retry time was deferred. Existing pauses and service-wide
cooldowns still apply. Five consecutive transient failures still stop collection.

The job stays `failed` with `HTTP 500 (isolated race, manual retry required)`.

A duplicate participant number also leaves the whole field unsaved unless the
two rows are identical normalized scratches. The collector checks every row
before isolating the race. Normally the last ten requests for other runner
lists must include a success at the same meeting and no failures.

For a first attempt in the history queue older than the three-day refresh
window, two more cases allow backfill to continue immediately.

- All ten other requests succeeded for distinct fields within the past hour.
- The only failure in that window was an isolated first-attempt duplicate
  at the same meeting, and at least two other distinct fields there were
  saved successfully within the past hour.

When neither the normal nor additional checks pass for such a historical
duplicate, scheduled maintenance sets that field aside and defers the
history queue for one hour. Current refreshes, profiles and Toto remain
eligible under their usual limits. The deadline survives restarts.
Expiry lets other historical work continue. The rejected job stays failed.
Standalone runs retain the stricter stop when peer evidence is insufficient.
Other schema errors, provider refusals and operator pauses still stop the
worker. Never clear a global stop merely to restart the process.

The rejected request remains a `schema_error` in the ledger. An isolated job
shows `Duplicate participant number (isolated race, manual retry required)`.
Older failures without that marker still block collection until reviewed.

Only these isolated failures let other queues and older months proceed.
Missing fields remain missing and any previous observations stay intact.
The worker log records the path and, for HTTP 500, the streak length. The `status` command and
background JSON list up to 20 failed jobs, blocking failures first, with total
attempts and last success. A null last success means no observation.
Use the full list for review. A future `history_deferred_until` (Unix seconds)
means scheduled historical work is waiting. The command sends no requests.

```sh
docker compose exec -T web python -m hippos_analyst --db /data/hippos.sqlite3 status --all-failed
```

After investigating, requeue just the affected path. For example, from the
Compose project directory on the host, use the following commands.

```sh
docker compose exec web python -m hippos_analyst --db /data/hippos.sqlite3 status
docker compose exec web python -m hippos_analyst --db /data/hippos.sqlite3 retry /race/2011-06-20/LO/start/21
```

The next eligible collection pass can try that path again. Another HTTP 500
can immediately isolate it again because `retry` preserves the request ledger.
An isolated failure alone requires no `resume`.

## Gradual historical collection

1. Finish a small historical day and compare meeting/race/participant counts.
2. Seed a month; measure request volume, storage and missing-field rates.
3. Expand to the previous 12 months, then earlier years in bounded batches.
4. Discover horses through race entries. Selected profiles now add owners,
   breeders and bounded pedigree links; see [horse relationships](horse-relationships.md).
   Other profile/history endpoints still require a verified use and contract.

```powershell
python -m hippos_analyst seed --from 2025-10-01 --to 2025-10-31
python -m hippos_analyst run --max-requests 25 --daily-budget 100
```

The run returns when no jobs are due, a stop/error occurs, or a budget is reached.
It is not an always-on daemon. Jobs with lower priority numbers run first; dates
are newest first within a priority.

For an intentional refresh, requeue the daily calendars with `--refresh`.
Processing those calendars requeues completed dependent race-list and field jobs.

```powershell
python -m hippos_analyst seed --from 2026-10-22 --to 2026-11-05 --priority 10 --refresh
```

Proposed future cadence: daily upcoming-calendar updates, additional selected
pre-race field snapshots, results the following day, and a correction check about
a week later. No such refresh schedule is currently configured. It must share the
same budget as the [active historical backfill](backfill.md).

At 500 requests/day, 20,000 requests need at least 40 days, plus ongoing updates
and retries. This is arithmetic, not an estimate of the unmeasured Hippos archive.

## Verification

Profile seeding is offline and bounded: `seed-profiles --limit 5 --generations 2
--priority 90`. Explicit `--id` selection must reference a horse already in this
archive; `--refresh` is allowed only with that explicit selection. Profile jobs
use the ordinary collector and its shared limits, never a separate request budget.
The daily schedule's profile policy and current allowance are in [backfill](backfill.md).

```powershell
python -m unittest discover -s tests -v
```

Tests use synthetic API-shaped fixtures and temporary SQLite files; they make no
external requests. They cover discovery, persistence, repeated imports, corrections,
field removals, pauses, retry delays, daily budgets, interruption, foreign meetings,
identifier precision, privacy filtering and malformed responses.

Exit codes: 0 for normal completion/idle/local budget limits; 2 for failures,
provider stops or deferred retries; 130 for Ctrl+C. Inspect `status` before running
again after a nonzero exit.

### Initial verified run — 22 October 2026

- `python -m unittest discover -s tests -v`: 27 tests passed.
- A bounded live run of 13 requests imported the Finnish meeting on 2025-10-22:
  Helsinki/Vermo (`H`), 11 races, 108 entries and 108 distinct horse IDs.
- All 13 responses were HTTP 200 and all 13 jobs completed. No failed or pending
  jobs remained. The fields included race numbers 1–10 and 21.
- Minimum measured request-start spacing: 15.0001 seconds.
- SQLite `integrity_check`: `ok`; `foreign_key_check`: no issues.
- Local calendar output was verified, including Finnish Unicode through Windows
  pipes. The database is ignored by Git; local documentation links resolve.

This verifies that specific meeting, not historical completeness or any prediction
quality. The live process exited; no unattended worker or schedule remains active.

### UI sample expansion — 22 October 2026

Seeded 2026-10-21 through 2026-10-23 with priority 10, then ran
`python -u -m hippos_analyst run --max-requests 60` using the default 15-second delay.
The worker exited normally after 42 requests when the queue became empty.

- All 42 new responses were HTTP 200; no rate limit, access refusal or failed jobs.
- Minimum measured spacing within the run: 15.00014 seconds.
- Total archive: 4 meetings, 47 races, 468 entries, 456 distinct horse IDs,
  55 snapshots and 55 successful requests. All 55 jobs are done.
- New meetings: Helsinki/Vermo (21 October), Forssa/Pilvenmäki (22 October), and
  Lappeenranta/Lappee (23 October). The earlier 2025-10-22 sample remains.
- SQLite integrity and foreign-key checks passed after collection.
- Today's fields are snapshots taken during the meeting; later results are not
  automatically collected. Tomorrow's fields may also change before race start.

The collector is stopped. The local UI can remain running without sending any
upstream requests. Refreshes and broader backfills still require explicit runs.

### Larger sample and workspace pass — 22 October 2026

Queued 2026-10-08 through 2026-10-29 at priority 20; 19 new daily calendars were
added because previously collected dates were already present. Started a bounded
`python -u -m hippos_analyst run --max-requests 80` with the same 15-second spacing
and 500-request daily ceiling. Newest dates are processed first.

Checkpoint after 46 new requests (22 October, approximately 20:32 Helsinki time):

- All 46 were HTTP 200 and saved successfully, with no failed jobs or provider stop.
- Total archive: 9 meetings, 84 races, 867 entries and 813 distinct horses.
- Minimum measured request-start spacing in this batch: 15.00008 seconds.
- SQLite integrity and foreign-key checks passed during collection.
- New upcoming meetings include Turku, Helsinki, Tampere and Seinäjoki. Turku's
  29 October race list was empty at observation time; the UI shows that explicitly.

This is an **in-progress checkpoint**, not the final batch count. The bounded worker
was left running while handing over the UI, and will stop at 80 requests, an empty
due queue, the daily budget, or the existing error/access/rate-limit conditions.
No recurring scheduler was added. Check `python -m hippos_analyst status` before
starting a subsequent run; remaining dates and discovered fields stay queued.
Never resume a provider refusal automatically.

### Larger sample completed — 22 October 2026

The 80-request batch above subsequently exited normally at its run limit. All
80 requests succeeded; minimum request-start spacing was 15.000082 seconds.
Final totals: 11 meetings, 120 races, 113 collected fields, 1,195 entries,
1,126 horses, and 135 snapshots/successful requests. There are 19 pending jobs
and no failed jobs. SQLite integrity, foreign keys, snapshot hashes, and current
field/snapshot comparisons passed. No new batch or recurring schedule was started.

The [end-to-end audit](audit-2026-10-22.md) records the detailed checks and a
synthetically reproduced 503 Retry-After cooldown defect. That defect and the
other seven findings are now [fixed and verified](audit-fixes-2026-10-22.md).
No live provider error or cooldown occurred in this sample. The fix pass did not
start a new collection run; 19 jobs remain queued.


## Scheduled maintenance (25 October 2026)

**Current policy (12 November):** see [collection expansion](collection-expansion.md).
The continuous worker now uses two-second Hippos spacing and 5,000 attempts/day, seeds up
to 100 profile roots/day, audits all four JSON endpoint families and caches advertised
horse photos. Recent refresh ages are one/six/24 hours according to date. Earlier
policy figures below describe the original maintenance rollout, not current limits.

`python -u -m hippos_analyst maintain --date 2026-10-25 --max-requests 40`

Pass the current **Europe/Helsinki** date; the example date is not a permanent
schedule argument. The command holds the existing worker lock through planning
and all three collection phases. It has no background subprocesses and does not
clear pauses, reset budgets or retry failed jobs. The bounded CLI defaults to 30-second
spacing and 200 combined attempts per UTC day. The deployed continuous worker
shares its paced slots with automatic pre-race work. Failed jobs
block both providers and maintenance except for isolated race failures.

Each wake-up permits at most 20 refresh, 10 profile and 10 historical requests.
Unused shares are not borrowed, so maintenance cannot consume extra requests just
because one queue is empty. `--max-requests` may be 4–40; smaller runs divide their
allowance in the same 1/2, 1/4, remainder proportions. A provider stop, schema
error, failure, cooldown or daily-budget stop prevents later phases from running.

Refresh planning covers Helsinki today minus three days through today plus seven.
Calendars, known race lists and fields are eligible when their last successful
observation is at least 24 hours old. Children discovered by a refreshed parent
inherit this age check. Unfinished jobs keep their attempts and Retry-After;
failed jobs are never reset. Old snapshots remain available when current fields
change. This updates scratches, entrants, times and published results, subject
to queue capacity. It is not a live feed or a guaranteed 24-hour completion SLA.
Corrections published after the recent three-day window are not automatically
revisited by this policy.

At most five new known participant roots are seeded per Helsinki day, only after
pending profiles finish. A persisted `maintenance_state.profile_seed_day` prevents
duplicate batches across restarts. Two ancestor generations remain the maximum;
completed profiles are not automatically refreshed and ancestor stubs do not
become new roots.

History gets its own request share. Starting from October 2026, planning fills
missing calendar days, then walks backward one month at a time. Every discovered
calendar/race/field must have a successful observation for complete coverage.
Planning can advance past isolated runner failures. A pending refresh does not
erase earlier coverage. The isolated
October 2025 sample cannot skip intervening months. Pending historical work blocks
another month's seeds; twelve consecutive observed empty months stop expansion
for investigation. Profile completion never establishes racing-history coverage.

After an outage, the same history share also covers dates between the October
2026 backfill and the rolling refresh window. Maintenance queues calendars
that were missed or last observed before the end of their Helsinki day.
At most 31 calendar jobs can be outstanding in that interval from this
recovery step. The ordinary calendar response refreshes listed races and
fields. A successful observation after the race day ends the recovery for
that calendar. This does not guarantee a final result for every field.
Existing pending jobs, cooldowns and failed paths retain their state.

The owner replaced the Windows schedule with a standalone continuous worker on
2 November 2026. It runs immediately with `--continuous --delay 15 --daily-budget 2000`,
without a sign-in trigger, OS service or Codex automation. It keeps the shared lock
for its lifetime, calculates the current Helsinki date per pass, records rotating
logs/status and checks SQLite integrity. It continues between batches without
an hourly wait, sleeps through the UTC daily cap or provider cooldown, and exits
on a persistent pause or blocking failure. See [background operation](background.md).
No extra Toto polling or new Toto targets are scheduled.

The twelve-empty-month boundary now persists a collector pause before scheduling
refresh/profile work or issuing a request. This makes the boundary enforceable
without a chat agent. Unexpected background errors also persist a pause while
preserving an existing provider reason and cooldown. The worker never
clears these pauses or retries failed-status jobs. Transient errors end the pass;
a later pass after the stored cooldown (at least 60 seconds) may retry a pending job.

## Result parser repair — 10 November 2026

The [versioned runner repair](result-parsing.md) retains companion result codes
and additional reviewed racing fields, inventories received field names, and
queues old snapshots for one bounded refetch. The continuous worker consumes the
already-seeded repair queue under the same ledger, lock, shares and limits.
`python -m hippos_analyst repair-results` reports current coverage without fetching.
See [backfill progress](backfill.md) for the dated verification checkpoint.
