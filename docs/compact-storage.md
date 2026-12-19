# Compact storage and recovery

Compact storage is opt-in. The normal application still creates version 1 archives.
Opening an existing version 1 archive never activates packing. The converter builds
a new directory with a version 2 archive and sibling prediction database. Python
3.11+ with SQLite JSON functions and the standard zlib module is required.
For the managed VM use the [release checklist](compact-cutover.md).

## Convert and check a copy

Use a private local disk. Keep an independent, verified backup and allow free
space for a working copy of the input, the converted pair, SQLite journals, sort
space and a separate backup. For rollback, allow room for the larger version 1
pair. The source remains in place throughout both operations. Do not schedule
another backup, training or conversion into the same workspace.

1. For a rehearsal use a trusted Hippos ZIP. For a cutover stop the collector,
   watcher, web server, training and manual writers first. Ensure nothing can
   restart against the old directory. Take a final backup, including the selected
   model. For example, with the working directory at the repository root and an
   existing private parent directory named `work`:

   ```powershell
   python -m hippos_analyst.backup --db data/hippos.sqlite3 --model data/models/active --output work/bundles
   python -m hippos_analyst.backup --restore work/bundles/SELECTED.zip --output work/source
   python -m hippos_analyst.compact pack --db work/source/hippos.sqlite3 --model work/source/models/active --output work/compact
   ```

   Substitute the actual ZIP and model directory names. Omit both model flags if
   there is no deployed model. Preserve older artifacts, training copies and the
   matching software environment separately. The converter copies only the
   selected model and report. Logs and worker process state stay outside the pair.
   Keep the same basename for the archive and its sibling throughout.

2. The converter requires a stopped source with no outstanding WAL or rollback
   journal. Use the restored backup if necessary. Never discard a journal.
   Conversion initializes indexes on a staging copy, compares every logical row
   with the initialized source, checks snapshot digests, integrity and foreign
   keys, then publishes the directory by rename. Existing destinations are
   refused. A hard kill can leave a private staging directory. After checking
   that no job is running, retry against the untouched source with a new output
   path. A published directory is a complete pair. Do not activate staging files.

3. Check the new path before enabling writes.

   ```powershell
   python -m hippos_analyst --db work/compact/hippos.sqlite3 status
   python -m hippos_analyst --db work/compact/hippos.sqlite3 serve --port 8766
   ```

   Compare coverage, a race, recent form, people, analytics and saved forecasts
   against the source. Back up and restore the new pair into another fresh
   directory with the commands above. Check available disk and read latency.

4. Activate deliberately by selecting the same verified directory for web,
   collector, predictor and backups. For Compose use a fresh volume with the
   verified files at its root and the application version supporting both
   formats. Keep the prior volume stopped. Start web first, then the predictor
   with its selected model if it was previously running. Keep a stopped collector stopped.
   The queue, stop state and request budget carry over.

## Rollback after writes

Before new writes, the untouched old pair is sufficient. After any new writes
stop every process again and convert the latest compact pair to a new directory.
Use the same application version that wrote the compact files to run this step.

```powershell
python -m hippos_analyst.compact unpack --db work/compact/hippos.sqlite3 --model work/compact/models/active --output work/recovered
python -m hippos_analyst --db work/recovered/hippos.sqlite3 status
```

Check recent observations and forecasts there, then point all services at the
recovered pair. Never mix sibling databases from different generations.

## Format and limitations

Snapshot IDs, paths, request chronology, parser versions, full minimized bodies
and hashes survive. Current entries point to positions in immutable fields.
Dates, IDs, name evidence and numeric results remain indexed for search and
leaderboards. Previously listed races missing from a current list retain their
own evidence. Prediction metadata shares a key per model, race, mode and
signature. Forecast checks keep their separate freshness semantics.

Each inserted observation or prediction can seal one group of eight snapshots
or sixteen prediction bodies. Incomplete groups remain plain rows. Runner
blocks store each distinct set of keys once. A missing key selects a different
set while a null remains a value. Other groups store original text. Both use
lossless DEFLATE compression inside SQLite. The process caches up to 96 inflated
blocks, 128 decoded fields and 256 serialized results by immutable content.
Leaderboards use role, date range and observation watermark. Scoring retains
one range of up to 1,500 results per mode and checks the model, prediction and
observation watermarks before reuse. Corrections can leave unused
dictionary entries. Converting through version 1 and back rebuilds the indexes.

Each converted database pair carries a shared generation ID. Keep both files
together even when forecasts are empty. New ZIPs include a SHA-256 manifest.
Only legacy ZIPs can omit it. Restore checks membership and hashes before
publication. The hashes detect accidental changes. Only restore trusted ZIPs.

Use `store.connect` for application writers and `packing.readonly(Path(...))`
for SQL inspection. SQLite tools without the decoder cannot read all logical
views. Legacy applications and direct updates to the old entries table are
unsupported on version 2. Use the collector to record corrections.

The offline research script `scripts/benchmark_compact.py` measures a different,
read-only layout. Its file sizes exclude the transactional structures required by
the application. Measure the actual converted pair and ZIP before provisioning.
