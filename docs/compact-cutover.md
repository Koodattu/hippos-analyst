# Hippos compact cutover on the VM

Use the coordinator's exclusive release window. Keep the deployment runner
and backup timer from racing the switch. Web, predictor and collector were running at the last live check. Confirm all
three before proceeding. Pause the collector with a unique marker so an in-flight
request can finish. Never clear a provider stop or reset its budget or cooldown.
Keep web serving reads until the verified volume is ready.
Keep the old image IDs, volume, original cutover ZIP, final pre-switch backup,
and original Compose configuration until rollback retention ends.

## Capacity and prerequisites

The November rehearsal used a 1,000 MiB indexed input. Conversion peaked
around 1,180 MiB **additional** files in the local staging directory and
unpacking used about 1,189 MiB additional, excluding input and retained backups.
The shared Docker filesystem free-space delta reached 3,475 MiB during the
Linux run. That includes concurrent activity and is not per-container usage.
Use a private local volume for SQLite sorts and monitor free space. For a 3.61 GiB input
reserve at least 6 GiB free on the Docker volume filesystem for the staged
copy, converted output, journals and SQLite sorts. Allow 6 GiB free in the
backup directory for the incoming ZIP, restored source, compact ZIP and
restore proof. If they share a filesystem allow at least 12 GiB free after
building images, in addition to retained files and normal VM headroom.
Recalculate with current sizes first. For immediate rollback after writes
retain another 5 GiB free or release only the verified disposable rehearsal
copies first. Use a fresh private directory for each attempt.

Run Bash as the deployment operator in the production checkout. Use the same
Compose project and merged files as the runner including its existing ingress
override. These commands assume that the current invocation of `docker compose`
already uses those files. The runner sets the two-file list explicitly.
The base file reads the selected volume from the checkout's private environment.
Do not add another Compose file.

```bash
set -euo pipefail
cd /srv/projects/hippos-analyst
export COMPOSE_FILE=compose.yaml:/srv/projects/deployments/overrides/hippos-analyst.yaml
dc() { docker compose "$@"; }
dc --profile '*' config --quiet
dc --profile '*' ps -a
COLLECTOR=$(dc ps -q --status running collector)
test -n "$COLLECTOR"
WEB=$(dc ps -q web)
test -n "$WEB"
OLD=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$WEB")
test -n "$OLD"
WAS_PREDICTING=$(dc ps -q --status running predictor)
test -n "$WAS_PREDICTING"
TIMER=$(systemctl is-active hippos-backup.timer || true)
PREVIOUS=before-$(date -u +%Y%m%dT%H%M%SZ)
docker tag "$(docker inspect -f '{{.Image}}' "$WEB")" "hippos-analyst:$PREVIOUS"
docker tag "$(docker inspect -f '{{.Image}}' "$WAS_PREDICTING")" "hippos-analyst-predictor:$PREVIOUS"
dc build web predictor
service_field() {
  dc --profile '*' config --format json | python3 -c '
import json,sys
s=json.load(sys.stdin)["services"]
key=sys.argv[1]
if key=="dir":
    print(next(m["source"] for m in s["backup"]["volumes"] if m["target"]=="/backups"))
elif key=="model":
    print(s["predictor"]["command"][-1])
else:
    print(s[key]["image"])' "$1"
}
IMAGE=$(service_field web)
PREDICTOR=$(service_field predictor)
MODEL=$(service_field model)
BACKUPS=$(service_field dir)
test "$MODEL" = "/data/models/$(basename "$MODEL")"
df -h "$BACKUPS" "$(docker info -f '{{.DockerRootDir}}')"
docker volume inspect "$OLD" --format '{{.Name}}'
dc exec -T web python -m hippos_analyst --db /data/hippos.sqlite3 status
```

Record the current request count, pauses, failures, queues, latest forecast
and race, one profile and the configured model. Inspect only the necessary
aggregate data in private. Check there are no other mounts or writers using
the volume. Keep any unrelated artifacts, training copies and diagnostics
on the prior volume. The worker's JSON status and rotating logs are historical
diagnostics. The queue, rate limits, pauses and attempt history are in SQLite.
Never copy the worker lock, live WAL or shared memory files individually.

## Freeze, back up and stage

Use `ACTION=pack` for the forward move. To roll back after writes repeat this
section with the current compact configuration and `ACTION=unpack`, a new run
ID and a fresh destination. The converter needs the new application image
in either direction. The final pre-switch backup and proof are private rollback
artifacts outside scheduled retention. Keep `HIPPOS_BACKUP_KEEP=1` for daily ZIPs.

```bash
ACTION=pack
RUN=hippos-${ACTION}-$(date -u +%Y%m%dT%H%M%SZ)
NEXT=$RUN
WORK="$BACKUPS/$RUN"
test ! -e "$WORK"
if docker volume inspect "$NEXT" >/dev/null 2>&1; then exit 1; fi
sudo systemctl stop hippos-backup.timer
test "$(systemctl show -p ActiveState --value hippos-backup.service)" = inactive
# Save this marker for recovery if the shell disconnects.
HOLD="offline-$RUN"
echo "$HOLD"
hold_collector() {
  dc exec -T web python -c '
import sqlite3,sys
with sqlite3.connect("/data/hippos.sqlite3",timeout=30) as db:
    if sys.argv[1]=="hold":
        cur=db.execute("UPDATE control SET paused_reason=? WHERE id=1 AND paused_reason IS NULL",(sys.argv[2],))
    else:
        cur=db.execute("UPDATE control SET paused_reason=NULL WHERE id=1 AND paused_reason=?",(sys.argv[2],))
    if cur.rowcount != 1:
        raise SystemExit("Pause changed. Investigate before continuing.")' "$1" "$HOLD"
}
hold_collector hold
# The background CLI returns 2 for a deliberate pause as well as a failure.
test "$(timeout 180 docker wait "$COLLECTOR")" = 2
dc exec -T web python -c '
import sqlite3,sys
with sqlite3.connect("file:/data/hippos.sqlite3?mode=ro",uri=True) as db:
    assert db.execute("SELECT paused_reason FROM control WHERE id=1").fetchone()==(sys.argv[1],)
    assert db.execute("SELECT outcome FROM requests ORDER BY id DESC LIMIT 1").fetchone()!=("interrupted",)
' "$HOLD"
dc exec -T web tail -n 4 /data/hippos.background.log
dc stop -t 120 predictor
test -z "$(dc ps -q --status running collector predictor)"
dc exec -T web python -m hippos_analyst --db /data/hippos.sqlite3 status
# Verify the marker still matches and no other application writers remain.
docker ps --filter volume="$OLD" --format '{{.Names}}'
BUNDLE=$(dc run --rm --no-deps -T backup python -m hippos_analyst.backup \
  --db /data/hippos.sqlite3 --model "$MODEL" --output "/backups/$RUN")
test -s "$WORK/$(basename "$BUNDLE")"
docker volume create "$NEXT"
docker run --rm --network none --pull never --user 0:0 -v "$NEXT:/data" "$IMAGE" \
  python -c 'from pathlib import Path; import os; p=Path("/data"); assert not any(p.iterdir()); os.chown(p,10001,10001)'
stage() {
  docker run --rm --network none --pull never --user 10001:10001 --cpus=1 \
    --memory=768m --read-only --tmpfs /tmp:size=32m,mode=1777 \
    -e SQLITE_TMPDIR=/data -v "$NEXT:/data" -v "$WORK:/work" "$IMAGE" "$@"
}
stage python -m hippos_analyst.backup --restore "/work/$(basename "$BUNDLE")" --output /work/source
stage python -m hippos_analyst.compact "$ACTION" --db /work/source/hippos.sqlite3 \
  --model "/work/source/models/$(basename "$MODEL")" --output /data/ready
stage python -m hippos_analyst --db /data/ready/hippos.sqlite3 status
PROOF=$(stage python -m hippos_analyst.backup --db /data/ready/hippos.sqlite3 \
  --model "/data/ready/models/$(basename "$MODEL")" --output /work/proof)
stage python -m hippos_analyst.backup --restore "$PROOF" --output /work/check
stage python -m hippos_analyst --db /work/check/hippos.sqlite3 status
```

Compare the status to the frozen source. Check the bundle and both model
files. The converter checks every logical row, snapshot digests, foreign keys
and SQLite integrity. A nonzero exit, discrepancy or incomplete stage blocks
selection of this volume. Retry from a fresh run ID. The old volume is intact.
The final file moves below are private to the new, unselected volume.

```bash
stage python -c '
import sqlite3
from contextlib import closing
from pathlib import Path
p=Path("/data")
d=p/"ready"
assert set(p.iterdir())=={d}
for file in d.glob("*.sqlite3"):
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]==0
assert {x.name for x in d.iterdir()}=={"hippos.sqlite3","hippos.predictions.sqlite3","models"}
for item in list(d.iterdir()):
    item.rename(p/item.name)
d.rmdir()'
docker run --rm --network none --pull never --user 10001:10001 \
  -v "$NEXT:/data:ro" -e MODEL="$MODEL" "$PREDICTOR" python -c '
from hippos_analyst import native_prediction
import os
from pathlib import Path
native_prediction.scores(os.environ["HIPPOS_CATBOOST_LIBRARY"],
                         Path(os.environ["MODEL"])/"model.cbm", [])'
```

## Select, verify, then resume both writers

Persist the selected volume in the checkout's existing private `.env` file.
Set `HIPPOS_ARCHIVE_VOLUME` to the actual value printed for `NEXT` and
`HIPPOS_ARCHIVE_EXTERNAL=true`. Keep `HIPPOS_BACKUP_KEEP=1` and preserve all
other settings including the existing ingress override. Use the same values
for the timer, boot unit and update runner. Do not rely on shell exports.
Confirm the active service list is still just web and the marker is unchanged
before switching. No process may be writing to the source during staging.
If the SSH account cannot read the private backup directory, run the file
existence checks as the backup owner and keep the directory private.

```bash
echo "$NEXT"
# Persist the settings described above before proceeding.
unset HIPPOS_ARCHIVE_VOLUME HIPPOS_ARCHIVE_EXTERNAL HIPPOS_BACKUP_KEEP
export NEXT
dc --profile '*' config --quiet
dc --profile '*' config --format json | python3 -c '
import json,os,sys
c=json.load(sys.stdin)
assert c["volumes"]["archive"]["name"]==os.environ["NEXT"]
assert c["volumes"]["archive"]["external"]
assert c["services"]["backup"]["command"][-1]=="1"
assert c["services"]["web"]["environment"]["HIPPOS_REQUIRE_ARCHIVE"]=="1"
for name in ("web","predictor","collector","backup"):
    assert any(v["target"]=="/data" and v["source"]=="archive"
               for v in c["services"][name]["volumes"])'
dc up -d --no-build --no-deps --force-recreate --wait web
dc exec -T web python -m hippos_analyst --db /data/hippos.sqlite3 status
dc exec -T web python -c 'from urllib.request import urlopen; assert urlopen("http://127.0.0.1:8765/healthz",timeout=5).read()==b"ok"'
test -z "$(dc ps -q --status running collector)"
```

Check ingress and the same race, profile, watchlist, leaderboard and prediction
results as before. In a fresh shell confirm the persisted configuration selects
the verified volume. Then resume the watcher and collector. If the marker no longer matches, stop and investigate.

```bash
dc up -d --no-build --no-deps --force-recreate predictor
dc logs --tail 10 predictor
hold_collector release
dc up -d --no-build --no-deps --force-recreate collector
for svc in web predictor collector; do
  cid=$(dc ps -q --status running "$svc")
  test -n "$cid"
  test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$cid")" = "$NEXT"
done
dc exec -T web python -m hippos_analyst --db /data/hippos.sqlite3 status
dc logs --tail 10 collector
if [ "$TIMER" = active ]; then sudo systemctl start hippos-backup.timer; fi
dc --profile '*' ps -a
```

Verify the watcher completes a pass and the collector reports a new observation
or its expected budget wait, with no reset of the attempt ledger. Verify the
next scheduled backup and the update runner's exact selection
before lifting the deployment hold. Keep all recovery
generations until the owner approves retiring them. Never use `down -v`.

## Failure and reversion

Before any new application writes, stop the new services, restore the original
Compose settings and previous image tags (`HIPPOS_IMAGE_TAG=$PREVIOUS`), then recreate web on the original
volume. Confirm the mount by inspection. Clear only the matching run marker
with `hold_collector release` and start predictor and collector if they were
stopped. If a hold failed before stopping them, inspect their state first.
Restore the backup timer to its recorded state even on abort.

After any new writes, keep the compact-capable image and repeat the stopped
backup, conversion, proof and selection steps with `ACTION=unpack`, updating
`OLD` to the currently active volume. Keep the previous compact volume stopped.
Verify the newest requests, forecast checks, model and prediction IDs in the
recovered store before reopening. Selecting the original volume at this point
would lose the intervening observations and forecasts.
