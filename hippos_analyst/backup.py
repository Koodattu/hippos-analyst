"""Create a compressed, restorable backup of the runtime archive."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from . import packing
from .prediction_store import check_pair, path_for


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_model(model, predictions):
    from . import prediction_features
    with (model / 'model.cbm').open('rb') as stream:
        if stream.read(4) != b'CBM1':
            raise ValueError('Invalid CatBoost model')
    report = json.loads((model / 'report.json').read_text(encoding='utf-8'))
    if report.get('features') != prediction_features.FEATURES or report.get('feature_version') != prediction_features.FEATURE_VERSION:
        raise ValueError('Model feature schema mismatch')
    with closing(packing.readonly(predictions)) as db:
        row = db.execute('SELECT report FROM models WHERE id=?', (report['id'],)).fetchone()
        if row and json.loads(row[0]) != report:
            raise ValueError('Model report differs from the registered report')


def check_copy(db):
    if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Backup integrity check failed')
    if packing.enabled(db):
        # SQLite checks page structure. Decode each block to check its compressed stream too.
        for payload, in db.execute('SELECT payload FROM blocks'):
            packing.decode_block(payload)


def restore(bundle, destination):
    """Restore a trusted project ZIP to a previously absent directory."""
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        ready = Path(tmp) / 'ready'
        ready.mkdir()
        manifest = None
        files = {}
        with ZipFile(bundle) as z:
            if len(set(z.namelist())) != len(z.namelist()):
                raise ValueError('Duplicate backup member')
            for name in z.namelist():
                if name == 'manifest.json':
                    manifest = json.loads(z.read(name))
                    continue
                parts = name.split('/')
                database = len(parts) == 1 and name.endswith('.sqlite3')
                model = (len(parts) == 3 and parts[0] == 'models' and parts[2] in ('model.cbm', 'report.json'))
                if not (database or model) or any(p in ('','.', '..') or '\\' in p or ':' in p for p in parts):
                    raise ValueError('Unexpected file in backup')
                path = ready.joinpath(*parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, path.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                files[name] = path
        main, = [p for p in ready.glob('*.sqlite3') if not p.name.endswith('.predictions.sqlite3')]
        if set(ready.glob('*.sqlite3')) - {main, path_for(main)}:
            raise ValueError('Unmatched prediction database')
        models = {p.parent for p in files.values() if p.parent != ready}
        if len(models) > 1 or any(not (m / name).is_file() for m in models for name in ('model.cbm', 'report.json')):
            raise ValueError('Incomplete or ambiguous model')
        with closing(sqlite3.connect(main)) as db:
            compact = packing.enabled(db)
        if compact or manifest is not None:
            if manifest != {name: digest(path) for name, path in files.items()}:
                raise ValueError('Missing or changed backup member')
        check_pair(main)
        if compact and models:
            check_model(models.pop(), path_for(main))
        for path in ready.glob('*.sqlite3'):
            with closing(sqlite3.connect(path)) as db:
                table = 'control' if path == main else 'models'
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    raise ValueError('Missing Hippos data in backup')
                check_copy(db)
        ready.rename(destination)
    return destination / main.name


def backup(database, destination, *, model=None, keep=None):
    if keep is not None and keep < 1:
        raise ValueError('Keep at least one completed backup')
    check_pair(database)
    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = destination / f'hippos-{stamp}-{uuid4().hex[:8]}.zip'
    with TemporaryDirectory(dir=destination) as staging:
        bundle = Path(staging) / 'backup.zip'
        with ZipFile(bundle, 'x', ZIP_DEFLATED, compresslevel=1) as output:
            # Archive observations referenced by saved forecasts must already exist.
            prediction_db = path_for(database)
            sources = [prediction_db, database] if prediction_db.exists() else [database]
            manifest = {}
            for source in sources:
                copy = Path(staging) / source.name
                with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as live:
                    with closing(sqlite3.connect(copy)) as snapshot:
                        live.backup(snapshot, pages=256)
                        check_copy(snapshot)
                        compact = packing.enabled(snapshot)
                manifest[source.name] = digest(copy)
                if compact and model is not None and source == prediction_db:
                    check_model(model, copy)
                output.write(copy, source.name)
                copy.unlink()
            if model is not None:
                for name in ('model.cbm', 'report.json'):
                    member = f'models/{model.name}/{name}'
                    manifest[member] = digest(model / name)
                    output.write(model / name, member)
            output.writestr('manifest.json', json.dumps(manifest))
        bundle.replace(target)
    if keep is not None:
        pattern = r'hippos-\d{8}T\d{12}Z-[0-9a-f]{8}\.zip'
        generations = sorted(p for p in destination.glob('hippos-*.zip') if re.fullmatch(pattern, p.name))
        for expired in generations[:-keep]:
            expired.unlink(missing_ok=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--db', type=Path, default=Path('data/hippos.sqlite3'))
    source.add_argument('--restore', type=Path, help='Restore a trusted backup to a new directory')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--model', type=Path, help='Also include this deployed model and its report')
    parser.add_argument('--keep', type=int, help='Number of completed generations to retain in output')
    args = parser.parse_args()
    if args.restore:
        if args.model or args.keep is not None:
            parser.error('--model and --keep apply only when creating a backup')
        print(restore(args.restore, args.output))
        return
    model = args.model
    if model is None and os.environ.get('HIPPOS_MODEL'):
        model = args.db.parent / 'models' / os.environ['HIPPOS_MODEL']
    if model is None and (args.db.parent / 'models' / 'active').is_dir():
        model = args.db.parent / 'models' / 'active'
    print(backup(args.db, args.output, model=model, keep=args.keep))


if __name__ == '__main__':
    main()
