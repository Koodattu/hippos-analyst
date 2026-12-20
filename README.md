# Hippos Analyst

A private educational Finnish harness-racing project. The first implementation
collects public Hippos calendars, race lists and participants/results into local
SQLite, with a resumable queue and conservative request limits.

Requires Python 3.11+; no third-party dependencies. Includes a Finnish local web
UI for the calendar, racecards/results, horse search and collected horse history.
The calendar shows meetings beside the selected race, with direct race links and
horse history that expands in place. Prior form is visible beside runners; Omat
hevoset saves browser-local shortcuts and upcoming entries. Aineiston kattavuus
shows which dates and fields have been collected. See [product direction](docs/product-direction.md).

```powershell
python -m hippos_analyst serve
```

Open [the local UI](http://127.0.0.1:8765). Browsing never contacts Hippos; run the
collector separately to add or refresh data. Use `--port 8766` if needed, or
`python -m hippos_analyst --db data/another.sqlite3 serve` for another archive.
There is no frontend build or package-install step.

The hosted site is [horse.koodattu.dev](https://horse.koodattu.dev).
For VM hosting, see the [Docker Compose deployment guide](docs/deployment.md).
The web and collector share a small image and a persistent SQLite volume.
Fresh forecasts use an optional CPU inference image.

[Compact storage](docs/compact-storage.md) is opt-in. The offline converter
verifies a new archive and prediction pair and keeps the original files intact.

```powershell
python -m hippos_analyst seed --from 2025-10-22 --to 2025-10-22
python -m hippos_analyst run --max-requests 3
python -m hippos_analyst status
python -m hippos_analyst calendar --from 2025-10-22 --to 2025-10-22
python -m hippos_analyst race --date 2025-10-22 --track H --number 1
```

The sample imports one day, its meeting's race list and one race field. Remaining
fields stay queued. `seed` alone does not make network requests. Defaults: one
worker, 15 seconds between requests, 25 requests per run and 500 per UTC day.

Read [collection operations](docs/collection.md) before expanding collection,
including the recorded Hippos robots restriction and persistent stop behaviour.
The local database is ignored by Git. This workspace uses a continuously running local
worker, independent of Codex. See [background operation and controls](docs/background.md)
and [the collection checkpoint](docs/backfill.md). Cloning the repository does
not start the worker; there is no Windows task or sign-in trigger.

[Documentation index](docs/README.md) · [API findings](docs/api-research.md) ·
[Architecture](docs/architecture.md) · [Roadmap](docs/roadmap.md)

```powershell
python -m unittest discover -s tests -v
node --test tests/ui.test.mjs tests/photos.test.mjs
```

Node.js is only needed to run the frontend logic tests. See [UI and verification](docs/ui.md).
[Veikkaus Toto collection](docs/toto.md) includes bounded automatic pre-race
observations for authorized private research and a separate manual pilot.
[Track profiles](docs/tracks.md) include a Finland map and photo cards, venue facts,
credited local photographs and links to collected meetings and races.
Experimental [CatBoost win predictions](docs/predictions.md) include a sortable
racecard column, chronological simulations, separate pre-race results and
validation before automatic model updates. Weather tests run offline only.
The software licence does not grant rights to the upstream datasets.

[Horse and people photos](docs/photos.md) can be imported from reviewed,
CC-licensed Commons files and displayed locally with attribution.

[Latest product changes and verification](docs/product-improvements-2026-10-22.md)
