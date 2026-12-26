# CatBoost win probabilities

Racecards show one sortable **Ennuste** column: the **Neuroverkko** probability
with the newest available **CatBoost** below it. CatBoost V4 appears only when V5
is missing, and leads the cell when there is no network forecast. A runner scratched before the forecast has no probability.
Unsupported races, missing forecasts, changed fields and stale inputs are explicit.
Historical test predictions are labelled **Historiallinen testi**, never presented
as forecasts saved before the race. Neither training nor prediction contacts a provider.

## Rolling winner model · 20 December 2026

**Ennusteet → Koko arkiston testi** shows the frozen historical experiment.
**Ennen lähtöä** scores actual time-stamped forecasts separately by model.
**Aiemmat testit** retains older backtests. Racecards prefer a real forecast
when one exists. If the field changes, a **Muutoksia ennusteen jälkeen** badge lists verified differences
and the original percentages remain visible only for matching horse IDs and
program numbers, including later withdrawals. They are never renormalized,
highlighted as current picks or counted in accuracy comparisons. Without a
verifiable snapshot the badge has no list. Replays still require an exact match.

### What the model learned

The initial v4 fit used 88,231 completed races and 900,883 starters from
23 June 2009 to 19 December 2026 in one snapshot. Collection continues to
backfill older races. These numbers describe that snapshot, not every race
ever run. From visible fields with runner data, 10,097 were unsupported, 133
lacked a single winner, 59 had invalid fields, one had an unknown result code,
105 were unsettled and 10 otherwise eligible races were on the current day.
Cancellations and missing fields never enter that input.

One CatBoost QuerySoftMax ranker compares starters within each race, with a
softmax over the field. The unit of prediction is a win, with fractional credit
for tied picks. A single winner and at least two starters are required.
Toto, lunch, local and pony competitions are supported for known categories,
start methods and disciplines. Trials and schooling races have different goals.
Unknown results are excluded. Scratches are removed before comparison.

All 44 numeric inputs come from the field or prior days. Horse form, earnings,
finish strength relative to opponents, gallops, earlier normalized win odds,
driver and trainer records and their pairings are separated by breed and
monté versus sulky. Comparable kilometre times also require the same start
method and distance within 200 metres. Driver and trainer records cover the
last 100 starts. Pair rates use a smoothed lifetime count for each combination.
No names or IDs are model inputs. No current result, final odds, running career
total or observed race-time weather enters a prediction. Day batches prevent
later races on the same day from leaking into earlier ones.

### Evidence for the choice

The development period was 2022–24 with training through 2021. Every row below
uses the same 16,243 races. Market comparisons use the same 13,266 complete
books. Ties split one point. Smaller log loss is better.

| Recipe | Winner credits | Credits on complete books | Mean log loss |
| --- | ---: | ---: | ---: |
| Conditional logit | 5,752 | 4,545 | 1.786 |
| LightGBM binary | 5,965 | 4,683 | 1.761 |
| LightGBM LambdaRank | 6,061.5 | 4,776 | 1.744 |
| CatBoost 160 trees, depth 6 | 6,065 | 4,784 | 1.744 |
| CatBoost 320 trees, depth 7 | 6,104 | 4,798 | 1.731 |
| CatBoost 300 trees, depth 5 | 6,099 | 4,795 | 1.735 |
| Same with pairing history | 6,138 | 4,818 | 1.731 |
| Pairings plus track, season and time | 6,133 | 4,799 | 1.731 |
| Final win-odds favourite | — | 5,542.5 | — |

Depth 5 kept training costs down for a similar number of correct selections.
The 160-tree specialist tests won 947 vs 950 for ponies, 238 vs 255 for
mounted horses, 3,123 vs 3,131 for warmblood sulky and 1,745 vs 1,729 for
coldblood/Finnhorse sulky. Splitting all groups lost 12 picks overall.
Pooling with separate histories preserves more examples in small categories.

Removing comparable times, driver history, earnings, previous odds, rating
or trainer history from binary LightGBM cost respectively 131, 84.5, 61.5,
48, 11 and 9.5 winner credits. Prior odds helped picks but slightly worsened
log loss. Adding pairings, venue history, season or time of day and weekday
individually gained 46, 36, 27 and 43 picks. These effects overlap. The
CatBoost check favoured just pairings. Changes this small can be noise.

For the [Open-Meteo previous runs](https://open-meteo.com/en/docs/previous-runs-api)
experiment we used only track coordinates and dates. Files named
`rolling-weather-<track>-<quarter-start>.json.gz` contain the UTC hourly
object with temperature_2m, precipitation and wind_speed_10m, each suffixed
`_previous_day1`. We matched the scheduled local time to its UTC hour and
excluded missing forecasts from the comparison. Tracks H, T, K, TK, L, O,
S, J, KU and P yielded 2,959 matching races in 2024 for training and 2,784
in 2025 for evaluation. Earlier training rows had missing weather.
With other context fixed, adding weather reduced CatBoost hits from 1,066
to 1,034 and increased mean log loss from 1.734 to 1.735. Binary LightGBM
stayed at 1,020. This tests one forecast horizon with sparse history. A
forecast for that hour may still be unavailable when an early card is issued.
There is no weather dependency in live predictions.

The selected recipe trained through 2024 scored **3,580/9,455** on 2025
through 19 December 2026, versus 3,541 without pairings. It gained 289 wins
and lost 250. On 7,553 complete books it scored **2,731 (36.2%)** against
**3,248.5 (43.0%)**, with log loss 1.788 vs 1.638. In 546 races after v3's
last fitting day that v3 could also score, v3 had 139 hits, v4 had 208 and
the final favourite had 250.5. All are retrospective comparisons. The
recent block was inspected during development. Treat future recorded forecasts
as the independent check. Neither winner accuracy nor log loss measures profit.

### Replay and updates

The first 500 races seed the first fit. Each of nine successive windows freezes
weights fitted before that window. Form advances after each whole race day.
Windows before 2025 use the original 38-input 160-tree recipe. Only the last
window uses the selected 44-input version. The final deployed weights trained
on all eligible days never score their own training labels in this study.
Archived field lists can reflect late scratches or corrections unavailable
at the original forecast time. The replay stays fixed as new data arrives.
The gap interval resamples whole track-days 500 times with a fixed seed.

The six-way network and CatBoost V5 each have nine walk-forward fits. The December 20
research snapshot contains additional earlier races, so its first test day
is May 24, 2009, versus July 27 for the original CatBoost replay. Each model
starts with 500 races. The comparison uses the 87,731 identical fields in
all three tests, including 73,053 with complete final odds. The network and
V5 each cover 88,658 fields.

| First pick | Winner credits on shared races | With complete final odds |
| --- | ---: | ---: |
| Six-way network | 34,504 | 28,079 |
| CatBoost V5 | 32,655 | 26,522 |
| CatBoost V4 | 30,041 | 24,366 |
| Final favourite | — | 29,634 |

V5 uses the expanded 1,133 columns in the network's input blocks. It ranks
starters with CPU QuerySoftMax, 600 trees of depth six and a field softmax.
It runs alongside the original 44-input V4 ranker. The full-period numbers
include model development races and later archive corrections. For prospective
performance, use the separate live comparison on identical fields with complete
odds. It retains the earlier network and V4 pair even before V5 settles.

To reproduce the private bundle from the locked GPU scores, run
`python -m scripts.racing_lab.neural_replay build ROOT SNAPSHOT CAT_RELEASE OUTPUT`
in the research environment. ROOT contains `study`, `walkExtended.json` and
the corresponding score files. Use the matching private snapshot and the
original CatBoost release. Pass the binary output on stdin to
`python -m scripts.racing_lab.neural_replay install /data/hippos.sqlite3 SHA256`
in the predictor only when releasing that replay. The one-time import
checks the digest, archive watermark and paired fields, then publishes
the scores and comparison together. For V5, repeat the build with a new output
path and `--cat5` using the matching `stable-pc` matrix and `finalCats/expanded`
checkpoint, metadata and preview logits. Install after the network replay.
The importer requires the same test windows and field signatures and inserts
the V5 seed in the same transaction. Backups include both. Neither
`neural_replay` nor `cat5_replay` contributes to live metrics or replaces live
forecasts. Racecards require a matching signature and starter numbers.

The existing predictor checks for new race inputs every minute. A change to
earlier days or a new Helsinki date rebuilds cached form. Today and future
fields are recomputed from that base. A forecast needs a field observation
at most 24 hours old, no results and more than five minutes to scheduled start.
The race signature includes scratches, participants, driver, trainer and time.

Once 500 eligible races on new completed days have accumulated since training
or the last challenge, a low-priority worker holds out the latest 250 or more
whole-day races and trains on everything earlier, including older backfills.
Both models face the same holdout. Only a strictly better log loss and at
least as many winner credits allow a full refit and atomic publication.
A rejection leaves the incumbent running. The last decision marker is a local
scheduling aid. Restoring a backup without it may repeat a rejected challenge.
The predictor shares a limit of 1.5 CPUs and 2,880 MiB with its training worker.
Training requires no external calls or changes to the collection budget.

Weights, model records and replay probabilities live in the backed-up
prediction sidecar. The existing mounted v3 artifact remains a fallback on
installations without a v4 model. The collector and web image need no ML stack.
Never load a release from an untrusted source.

### Repeating the experiment privately

Use the pinned ML environment. Keep all input, weather and release files
outside version control. The optional experiments command additionally uses
LightGBM 4.6.0 in a research environment. A later extract can contain revised
fields, so exact reproduction requires the same snapshot.

```text
python -m hippos_analyst.adaptive extract data/hippos.sqlite3 --output data/input.jsonl.gz
python -m hippos_analyst.experiments data/input.jsonl.gz --before 2026-12-20 --weather data
python -m hippos_analyst.adaptive build data/input.jsonl.gz --output data/release.gz --before 2026-12-20 --threads 4
```

The operator-only install command reads a trusted gzip release on standard
input and checks its model dimensions, watermark, dates, field counts and
probabilities before publishing the transaction. No second collector is needed.

## Previous model · monté and sulky · 10 November 2026

Previous artifact `data/models/20261110T151025Z-c251a9a4`, feature version **3**.
The earlier checkpoints below remain historical. Warmblood/coldblood TOTO monté
and sulky races are now supported; pony, trial, unknown-discipline and ambiguous
result fields remain excluded. No collection endpoints or budgets changed.

One pooled CatBoost model uses discipline as a categorical feature, general horse
form plus discipline-specific horse form, rider/driver and trainer history.
Comparable times use only the same discipline, breed, start method and distance
band. All histories still exclude the target date and future dates. Scratches
receive no probability, and known disqualified starters remain non-winners.

| Block | Sulky races | Monté races |
| --- | ---: | ---: |
| Train, through 26 August | 990 | 47 |
| Tune, 27 August–23 September | 239 | 11 |
| Calibrate, 24 September–11 October | 162 | 6 |
| Test, 12 October–9 November | 232 | 7 |

Monté top picks won **3/7** tests (42.9%); log loss 2.2358 versus 2.3036 for recent
form and 1.8843 for final market odds. Seven races are insufficient for a reliable
accuracy estimate. The paired monté log-loss difference versus form has a 95%
meeting-bootstrap interval of approximately [-0.485, 0.414], crossing zero.
Sulky top picks won 58/232 (25.0%). Different archive cohorts and repeated model
development mean these are experimental retrospective results, not a fresh
independent validation or proof of improvement. Final odds are benchmarks only.

The report records counts and comparisons by discipline. The racecard now shows
only the sortable win probabilities; model explanations and evaluation details
are kept off the calendar. The **Ennusteet** page retains evaluation metrics.
Old prediction records remain immutable. Jokimaa 9 November race 1 has nine
non-scratched historical probabilities summing to one. Live HTTP checks also
verified upcoming monté forecasts for Vermo 11 November race 4 and Teivo
15 November race 3. The restarted watcher initially generated 62 eligible forecasts.

The collector remains running. Its new observations automatically update forecast
features through `predict --watch`; they do **not** retrain the fixed model.
To learn new weights, run `train` again, inspect the chronological and discipline
reports, then restart the watcher with the resulting artifact. More data may help,
but improvement is not guaranteed. No automatic retraining or startup service was
added. Current model path: `data/prediction-current-model.txt`.

Verification: **163 Python and 36 JavaScript tests passed**, plus JavaScript syntax
checking and live HTTP/browser checks of probabilities, scratches, monté-specific
evaluation and historical labels. The browser reported no console errors.
The local server runs on port 8766 (PID 49420); forecast launcher PID 31652.

```powershell
.\.venv\Scripts\python.exe -m hippos_analyst.predictions predict --model data/models/20261110T151025Z-c251a9a4 --watch
```

This watcher is already running; do not start a duplicate. Collector PID 56060
was left uninterrupted. The race-field parser repair continues separately.

## Model and first evaluation

Version: `20261110T140810Z-d011870b`, CatBoost 1.2.10, CPU QuerySoftMax grouped by
race. Four CPU threads, seed 42, depth four, learning rate 0.04, up to 400 trees;
early stopping on the tuning block retained 182 trees. A separate calibration
block selected temperature 0.8 from a fixed grid. Scores become within-field
softmax probabilities; calibration remains imperfect, especially in sparse bins.

| Block | Dates | Races | Runner rows |
| --- | --- | ---: | ---: |
| Training | 22 Oct 2025–27 Aug 2026 | 970 | 10,057 |
| Early stopping | 28 Aug–23 Sep 2026 | 231 | 2,464 |
| Calibration | 24 Sep–11 Oct 2026 | 155 | 1,715 |
| Untouched final test | 12 Oct–9 Nov 2026 | 208 | 2,190 |

The first block includes the isolated October 2025 sample; the intervening
uncollected dates are not treated as observed races. All blocks split on dates,
so runners and meetings cannot straddle a split. Earlier results within test dates
may supply history for later dates, as in sequential forecasting, without refitting.

| Predictor | Winner log loss (lower is better) | Race Brier score | Top-pick win rate |
| --- | ---: | ---: | ---: |
| CatBoost | 2.0186 | 0.8361 | 24.0% (50/208) |
| Last-five-start win-rate baseline | 2.2072 | 0.8727 | 21.3% |
| Equal chance per starter | 2.3350 | 0.9012 | 9.9% |
| Normalized reciprocal final odds | 1.6627 | 0.7284 | 43.3% (90/208) |

Tied top predictions receive fractional credit. All 208 test fields had complete
positive odds, so the market comparison uses the same cohort. Final odds are a
retrospective benchmark, not an available-at-cutoff model feature. CatBoost beats
the two simple baselines, but does not beat the market. The paired meeting-block
bootstrap interval (500 resamples, seed 42) for CatBoost minus form log loss is
[-0.276, -0.104]. It measures sampling variation, not missing-data or hindsight bias.
The artifact report also includes breed segments and probability calibration bins.

The full retained-field audit contained 1,564 eligible races, 1,264 unsupported
types, 205 fields with unknown placing codes, five without a unique winner, and
70 unsettled fields. These counts are from the frozen training backup, not live
coverage. Exclusion of ambiguous results can bias this sample; predictions must
also be assessed prospectively before claiming dependable performance.

## Features and boundaries

- 22 inputs: track, breed, start method, distance, lane, distance handicap, field
  size; observed prior start counts, last-five form, days since last start,
  smoothed career/recent win rates, relative finishing position and gallop rate;
  recent comparable kilometre time and its sample count; driver/trainer recent
  smoothed rates and counts; form and time relative to this field.
- Track/breed/start method are categorical. Horse and person IDs only join history;
  no raw identity is a predictor. Rates use fixed weak priors (1/10 for horses,
  2/20 for people); people rates use at most 100 earlier eligible starts.
- Features are computed before incorporating any result on the same date.
  Current-race results, prize, gallop, odds, lifetime totals, equipment and profile
  attributes never enter the feature vector. Odds appear only in evaluation.
- Only ordinary warmblood/coldblood TOTO races, no monte, and known group/handicap
  start modes. Training requires status `2`, one winner, at least two starters,
  unique horse IDs and placings in 0..field size. No 100-series code interpretation.
- Times accept the verified `1.17.8` form (77.8 seconds/km). Comparable history
  uses the same breed/start method within 200 metres, among the last ten eligible
  starts. This is a coarse adjustment, not a complete track-condition speed figure.
- Read latest successful calendar/race/field snapshots, excluding removed/cancelled
  meetings. Missing history is explicit; archive history is not a complete career.
- Historical evaluation uses backfilled, latest observed facts. It is event-time
  reconstruction, not proof of the exact information available on the original day.
  No linear baseline or full rolling-origin model comparison was added in v1;
  those and more sophisticated speed adjustments remain possible later experiments.

## Reproduce and operate

The web server and collector still require only standard-library Python. Optional
training dependencies live in `.venv`; see `requirements-ml.txt` (CatBoost pinned)
and `requirements-ml-lock.txt` (the verified environment's transitive versions).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ml-lock.txt
.\.venv\Scripts\python.exe -m hippos_analyst.predictions train
.\.venv\Scripts\python.exe -m hippos_analyst.predictions predict --model data/models/20261110T140810Z-d011870b
.\.venv\Scripts\python.exe -m hippos_analyst.predictions predict --model data/models/20261110T140810Z-d011870b --watch
```

`train` creates a new immutable model directory, a consistent SQLite backup,
native `model.cbm`, and `report.json`. It saves predictions only for the held-out
test block and eligible upcoming races. It does not publish in-sample training
predictions. Keep the full directory to reproduce the experiment. Later training
runs must not be used to repeatedly optimize against this same final test block.

The separate `data/hippos.predictions.sqlite3` holds model reports and append-only
prediction versions. Records include model ID, source request watermark, field
request ID, input field signature, creation time, scheduled start and per-runner
probability/history count. Repeating the same model/field/source version is a
no-op. A later backtest cannot replace an existing prospective forecast in the UI.
The API reads this database without importing CatBoost and hides a prediction when
the field signature differs (including scratches, identities, drivers or schedule).

`predict --watch` checks for successful calendar, race-list or field requests once
per minute. Profile, photo and Toto requests alone leave the model inputs unchanged.
Each scoring pass reads the full archive request watermark and race history in one
SQLite read transaction, keeps feature rows for eligible fields and releases the
transaction before scoring. Offline training still saves its reproducible archive copy.
The [VM inference image](deployment.md) runs the frozen model with the CatBoost CPU
evaluation library. Local training and scoring can use the Python ML environment.
It was started windowless as PID 45696; launcher PID is in `data/predictions.pid`.
Logs: `data/predictions.stdout.log` and `data/predictions.stderr.log`. Verify process
identity before stopping it; this process is separate from the Hippos collector.
After reboot/sign-out it requires a manual restart, like the other local processes.
Use the desired new artifact path when deliberately switching to a newly trained model.

Prospective forecasts require an unsettled supported field observed within 24 hours,
no results, a date later than model calibration, and at least five minutes before
the scheduled start. The cutoff is rechecked after inference. No actual-off feed
is available. Existing pre-race forecasts remain viewable after the race; changed
fields hide old versions. The results page scores that accumulating cohort against
completed results when opened. It does not reconcile actual off times.

## Completed-race results

Open **Ennusteet** (`#/predictions`). The date-filtered, paginated page shows each
race's top pick, win probability, implied decimal odds (`1 / probability`), actual
winner, the winner's predicted rank, and hit/miss. Race and horse links retain the
results filters and page. Summary metrics cover the entire selected range, not
just the visible 30 rows. Historical reconstruction and forecasts saved before
the race are separate modes; the API never mixes them.

The latest model's saved versions are scored through
`GET /api/predictions/results?from=YYYY-MM-DD&to=YYYY-MM-DD&mode=backtest&offset=0`.
The latest version per race counts once. Changed field signatures, mismatched
identities, invalid probabilities, incomplete/unsupported results and absent
predictions are counted as exclusions. Forecast scoring also verifies creation
before the five-minute scheduled-start cutoff and observation before creation.
All three learned stages (training, tuning, calibration) must end **before** the
target date. Same-day and later outcomes never supply target features.

To calculate additional completed fields with the frozen model, without retraining:

```powershell
.\.venv\Scripts\python.exe -m hippos_analyst.predictions backtest --model data/models/20261110T140810Z-d011870b --from 2026-10-12 --to 2026-11-09
```

The command rejects any range starting on/before the latest fitting cutoff before
reading the archive or loading the model. It scores supported, completed races
whose scheduled start has passed, saves immutable backtest versions and prints
baseline metrics. It makes no network requests. Backtests are explicit runs;
the forecast watcher does not recompute historical backtests. The original frozen
training report is preserved, so its 208-race benchmark differs from a growing
archive evaluation. Reading the results page does not train or infer a model.

Verified 10 November against the enlarged archive with the unchanged model:

| Range | Evaluated races | Model top-pick wins | Final-odds favourite wins |
| --- | ---: | ---: | ---: |
| 12 Oct–9 Nov 2026 | 219 | 53 / 219 (24.2%) | 93 / 219 (42.5%) |
| 3–9 Nov 2026 | 40 | 11 / 40 (27.5%) | 15 / 40 (37.5%) |

For all 219 fields, CatBoost log loss was 2.0171 and race Brier score 0.8354;
final-odds log loss was 1.6639. All had complete odds, so both comparisons use
identical fields. The broader range also excluded 91 unsupported fields, 30
unknown placing-code fields and 26 unsettled fields. The model still trails the
market. These historical predictions use backfilled facts and are not evidence
of forecasts made before those races. Implied model odds are not offered payouts.

Results-page verification: 153 Python tests and 32 JavaScript tests passed.
Added checks cover all fitting cutoffs, removal of target/future outcomes,
probabilities/odds/ranks, fractional tie credit, invalid fields, forecast timing,
one version per race, aggregation before pagination, mode/date separation, invalid
API filters, and return navigation. Desktop and 390x844 browser checks verified
filters, pagination, race drill-down/back, prospective empty state and natural
vertical scrolling. Fixed multi-line race link hit areas during that verification.
The live results read model took about 0.35 seconds on the checked archive.

## Verification

### Result-code and monté investigation — 10 November 2026

**Follow-up:** the [result-parser repair](result-parsing.md) is now implemented,
with live confirmation of `hlo`/`106` and `hpl`/zero in Jokimaa race 2. The original
investigation below is a historical checkpoint. The current feature-version-2
artifact is `data/models/20261110T145450Z-d6e5c544`; its restarted watcher produced
60 eligible forecasts at verification. Known disqualified starters remain in
the field as non-winners; unknown codes still block scoring. The full legacy-field
refetch remains in progress. Monté eligibility is unchanged. See the repair
document for current evaluation counts, provenance and verification.

Lahti/Jokimaa 9 November, race 2 is a completed ordinary TOTO race. Gold Star
Mint has placing `1`; Blackriver Get On has placing `106`, gallop `true`, time
`1.23.5` and prize `0`. The current `result_reason` rejects the entire field as
`unknown_placing`. The importer does not retain `disqualifiedCode`, although the
official mobile frontend uses it alongside `placing`. Raw `106` in our UI and
the generic missing-prediction message are consequently misleading.

The previously downloaded official mobile bundle
`data/hippos-person-research-bundle.js` (SHA-256
`f0657991e8a6040c62697cd9d8cc3ded8698a557052ce2d6dc1ad6937406e260`)
contains `getPlacingValue(disqualifiedCode, placing, absent, simple)`. For `hlo`
it displays that prefix followed by `placing - 100`, so the pair `hlo` / `106`
renders `hlo6`. Other supplied disqualification codes are rendered as codes;
absence is separate. Therefore 106 alone is not a complete reason code and must
not be interpreted as an ordinary sixth place or automatically mapped to `hlo`.

[Hippos's official disqualification guide](https://www.hippos.fi/raviurheilu/ravikilpailusaannot/juoksun-hylkaamisen-syyt/)
defines `hlo` as galloping in the final 100 metres; when position was not improved,
the would-have-been placing and time are recorded. This supports an `hlo6`
interpretation, but the exact companion value for Blackriver Get On remains
unverified because the archive omitted it. No extra provider request was made
alongside the active collector; its shared lock was occupied and its stop state
was healthy. Do not claim a raw-response confirmation from this investigation.

Recommended correction (not implemented in this investigation): retain and
validate the companion result code, display disqualifications distinctly from
official finishing places, and model verified disqualified starters as non-winners
without discarding an otherwise valid single-winner field. Do not drop those
starters from the probability field or convert 106 to a normal sixth. Recover
missing codes through bounded refreshes with the shared ledger/lock. Rebuild
features and retrain a new version before claiming changed performance, since
historical result semantics and eligible cohorts will change. Unknown codes
should still fail closed. In the checked archive, 211 completed supported fields
were excluded for unknown placing codes, including 30 after the model cutoff.

Monté support is feasible but not validated by the current model. The archive
contained 77 completed warmblood/coldblood monté TOTO races (797 listed runner
rows), dated 14 May–9 November 2026: 70 warmblood and seven coldblood. Temporarily
evaluating only eligibility with the monté flag ignored yielded 71 otherwise
valid fields, including only seven after 11 October. No predictions or data were
changed by this count. A separate monté-only model would have little evaluation
evidence. Prefer testing a new pooled model with discipline as an explicit feature,
discipline-specific horse/rider form and comparable times, and separately reported
chronological monté metrics. Do not simply remove the existing monté guard: the
current model was fitted only on sulky races and cannot claim validated monté
probabilities. Continue collecting monté history before stronger conclusions.

146 Python tests passed in the ML environment, including real grouped CatBoost
training/save/load/prediction. 31 JavaScript tests passed. Tests exercise no current
outcome/odds leakage, same-day exclusion, chronological grouping, unsupported
results, probability arithmetic, missing history, pre-start/staleness rules,
immutable storage, changed-field invalidation, source membership and snapshot
isolation. A discovered SQLite backup-reader handle leak was fixed before passing.

Live HTTP checks verified forecast, historical-test and unsupported race responses;
all tested fields summed to one. The sidecar passed SQLite integrity_check and
contained no forecast created inside the five-minute cutoff. Browser checks at
desktop and 390x844 verified the column, probability sorting, scratches, historical
labels and natural page scrolling. The existing wide table scrolls horizontally.
The local UI remains at http://127.0.0.1:8766; no deployment or Toto polling changed.

See [original plan](prediction-plan.md) and [historical odds evidence](toto-history-research.md).
