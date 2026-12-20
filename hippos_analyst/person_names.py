"""Conservative display names for Hippos's shared person IDs."""

import json
from itertools import chain

from . import directory_index, packing


def full_driver_name(entry):
    parts = [entry.get('driverFirstName'), entry.get('driverLastName')]
    if all(isinstance(part, str) and part.strip() for part in parts):
        return ' '.join(part.strip() for part in parts)
    return None


def compatible(short, full):
    """Accept a given-name prefix only with the complete, matching surname."""
    short_parts = short.casefold().split(maxsplit=1)
    full_parts = full.casefold().split(maxsplit=1)
    if len(short_parts) != 2 or len(full_parts) != 2:
        return False
    if short_parts[1] != full_parts[1]:
        return False
    given = short_parts[0].rstrip('.')
    if '-' not in given:
        return bool(given) and full_parts[0].startswith(given)
    initials = [part.rstrip('.') for part in given.split('-')]
    names = full_parts[0].split('-')
    return len(initials) == len(names) and all(
        initial and name.startswith(initial) for initial, name in zip(initials, names))


class PersonNames:
    @classmethod
    def from_archive(cls, db, entry_filter, identities=None):
        # The indexes cover the name fields. Only distinct names cross
        # into Python, even when a driver has appeared in thousands of races.
        args = () if identities is None else (json.dumps(sorted(identities)),)
        def scope(role):
            return (f" AND CAST(json_extract(data,'$.{role}Id') AS TEXT) IN (SELECT value FROM json_each(?))"
                    if identities is not None else '')
        profiles = (json.loads(row[0]) for row in db.execute(
            "SELECT data FROM horse_profiles WHERE json_extract(data,'$.trainerId') IS NOT NULL" + scope('trainer'), args))
        if packing.enabled(db):
            membership = directory_index.entry_filter(db, 'r.id')
            restriction = 'AND a.identity IN (SELECT value FROM json_each(?))' if args else ''

            def evidence(role):
                rows = db.execute(f"""SELECT a.identity,a.evidence FROM actors a
                    WHERE EXISTS (SELECT 1 FROM runners r WHERE r.{role}=a.id AND {membership})
                    {restriction} ORDER BY a.identity,a.evidence""", args)
                for identity, data in rows:
                    parts = json.loads(data)
                    if role == 'driver':
                        yield dict(driverId=identity, driverFirstName=parts[0], driverLastName=parts[1])
                    else:
                        yield dict(trainerId=identity, trainerName=parts[0])
            return cls(chain(evidence('driver'), evidence('trainer'), profiles))
        drivers = (dict(driverId=row[0], driverFirstName=row[1], driverLastName=row[2])
                   for row in db.execute(f"""SELECT DISTINCT CAST(json_extract(data,'$.driverId') AS TEXT),
                       nullif(json_extract(data,'$.driverFirstName'),''),nullif(json_extract(data,'$.driverLastName'),'')
                       FROM entries INDEXED BY entries_driver_names WHERE {entry_filter}{scope('driver')}""", args))
        trainers = (dict(trainerId=row[0], trainerName=row[1])
                    for row in db.execute(f"""SELECT DISTINCT CAST(json_extract(data,'$.trainerId') AS TEXT),
                        nullif(json_extract(data,'$.trainerName'),'') FROM entries INDEXED BY entries_trainer_names
                        WHERE {entry_filter}{scope('trainer')}""", args))
        return cls(chain(drivers, trainers, profiles))

    def __init__(self, entries):
        candidates = {}
        for entry in entries:
            for identity, name in ((entry.get('driverId'), full_driver_name(entry)),
                                   (entry.get('trainerId'), entry.get('trainerName'))):
                if identity is None or str(identity) in ('', '0') or not isinstance(name, str):
                    continue
                name = ' '.join(name.split())
                parts = name.split(maxsplit=1)
                if len(parts) == 2 and len(parts[0]) > 1 and not parts[0].endswith('.'):
                    candidates.setdefault(str(identity), {}).setdefault(name.casefold(), name)
        # Conflicting full names require review, even if an initial matches both.
        self.names = {identity: next(iter(names.values())) for identity, names in candidates.items()
                      if len(names) == 1}

    def resolve(self, identity, original):
        candidate = self.names.get(str(identity)) if identity is not None else None
        if candidate and (not original or original.casefold() == candidate.casefold() or compatible(original, candidate)):
            return candidate
        return original

    def entries(self, entries):
        for entry in entries:
            self.entry(entry)
        return entries

    def entry(self, entry):
        # Keep source names available in the response as well as in stored snapshots.
        for role in ('driver', 'trainer'):
            original = entry.get(f'{role}Name')
            name = self.resolve(entry.get(f'{role}Id'), original)
            if name != original:
                entry[f'{role}SourceName'] = original
                entry[f'{role}Name'] = name
        return entry


class ScopedNames(PersonNames):
    """Use the indexed evidence for people encountered in this request's snapshot."""
    def __init__(self, db, entry_filter):
        super().__init__(())
        self.db = db
        self.entry_filter = entry_filter
        self.loaded = set()

    def preload(self, identities):
        keys = {str(key) for key in identities if key not in (None, '', '0', 0)} - self.loaded
        if keys:
            self.names.update(PersonNames.from_archive(self.db, self.entry_filter, keys).names)
            self.loaded.update(keys)

    def entries(self, entries):
        self.preload(entry.get(key) for entry in entries for key in ('driverId', 'trainerId'))
        return super().entries(entries)

    def resolve(self, identity, original):
        if identity is not None and str(identity) not in ('', '0'):
            key = str(identity)
            if key not in self.loaded:
                self.preload([key])
        return super().resolve(identity, original)
