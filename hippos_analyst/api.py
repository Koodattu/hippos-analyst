"""The observed, public Hippos racing API. No login or browser session."""

import json
import re
import socket
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit

BASE_URL = "https://heppa.hippos.fi/heppa2_backend"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class SchemaError(ValueError):
    """A response cannot safely be interpreted using the observed contract."""


class DuplicateParticipant(SchemaError):
    """An otherwise validated race field has ambiguous program numbers."""


def iso_date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected a date in YYYY-MM-DD format")
    return value


def identifier(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise SchemaError('Invalid track or race identifier type')
    value = str(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise SchemaError("Invalid track or race identifier")
    return value


def calendar_path(day):
    return f"/race/search/{iso_date(day)}/{day}/"


def races_path(day, track):
    return f"/race/{iso_date(day)}/{identifier(track)}/races"


def runners_path(day, track, number):
    return f"/race/{iso_date(day)}/{identifier(track)}/start/{identifier(number)}"


def horse_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not re.fullmatch(r'[0-9]{1,30}', str(value)) or int(value) == 0:
        raise SchemaError('Invalid horse ID')
    return str(value)


def profile_path(value):
    return f'/horse/{horse_id(value)}'


def horse_photo_path(value, url):
    path = f'/images/horse/photo/{horse_id(value)}'
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname != 'heppa.hippos.fi'
            or parsed.port not in (None,443) or parsed.username or parsed.password
            or parsed.path != '/heppa2_backend'+path or parsed.query or parsed.fragment):
        raise SchemaError('Unexpected horse photo URL or identity')
    return path


@dataclass
class Response:
    status: int
    body: bytes = b""
    headers: dict | None = None

    def json(self):
        content_type = (self.headers or {}).get("content-type", "").split(";")[0].strip()
        if content_type != "application/json":
            raise SchemaError("Expected application/json")
        try:
            return json.loads(self.body)
        except (ValueError, UnicodeError) as exc:
            raise SchemaError("Response is not valid JSON") from exc


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(path):
    # Paths are derived from validated calendar records, never arbitrary URLs.
    if not re.fullmatch(r"/race/(?:search/\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}/|"
                        r"\d{4}-\d{2}-\d{2}/[A-Za-z0-9_-]+/(?:races|start/[A-Za-z0-9_-]+))|/horse/[0-9]{1,30}|/images/horse/photo/[0-9]{1,30}", path):
        raise ValueError("Unsupported Hippos API path")
    request = Request(BASE_URL + path, headers={
        "Accept": "image/jpeg" if path.startswith('/images/') else "application/json",
        "User-Agent": "hippos-analyst/0.1 (private educational research; single worker)",
    })
    try:
        with build_opener(NoRedirects()).open(request, timeout=30) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise SchemaError("Response exceeds the 8 MiB limit")
            return Response(response.status, body, {k.lower(): v for k, v in response.headers.items()})
    except HTTPError as exc:
        # Error pages and session headers are not archived.
        with exc:
            return Response(exc.code, headers={k.lower(): v for k, v in exc.headers.items()})
    except (URLError, TimeoutError, socket.timeout, OSError, HTTPException):
        return Response(0)


MEETING_FIELDS = "date trackCode startTime name eventType trackShortname trackType trackNumber meetNumber trackCondition temperature trackCity trackName canceled hasPublishedResults isFreeToPublish majorRace finnishTrack latitude longitude formattedTrackName".split()
MEETING_FIELDS += 'divisionFinal finnHorseChampionshipRace hoofLeagueRace ponyChampionshipRace specialRaceEventName'.split()
RACE_FIELDS = "date trackCode startNumber categoryNumber plannedTime actualTime startType startForm monte totoResultsReady publishFree eventType baseDistance finnishTrack trackNumber firstPrice priceSum status specialRace".split()
RACE_FIELDS += 'raceName levellingHeader tototvLink'.split()
RUNNER_PARSER_VERSION = 4
PROFILE_PARSER_VERSION = 3
PROFILE_TEXT_FIELDS = ('name', 'ownerName', 'breederName', 'birthDate', 'breedCode',
                       'breedFinName', 'gender', 'registrationCountry')
PROFILE_EXTRA_FIELDS = 'age bestRecord birthCountry birthCountryName color homeTrackCity homeTrackName origin registerNo registrationSuspended species trainerId trainerName tryOutPointsWithPause tryOutPointsWithoutPause ueln'.split()
BLUP_FIELDS = 'bestTimeOfYear blup estimateCertainty startAge timeDifference winningSum year'.split()
PHOTO_FIELDS = ('photoExist','photoUrl','lastModified')
PARSER_VERSIONS = {'calendar':2,'races':2,'runners':RUNNER_PARSER_VERSION,'profile':PROFILE_PARSER_VERSION}
RUNNER_FIELDS = "date trackCode startNumber startForm monte programNumber lane distance placing disqualifiedCode totalTime kilometerTime shortKilometerTime price winOdds winOddsStr horseId horseName horseBreed horseRegistrationCountry trainerId trainerName driverId driverName driverFirstName driverLastName gallop absent shoesFront shoesBack americanSulkyKEX startType testStartAccepted finnishTrack trackNumber horsePriceSum record recordType recordMonte status startAmount condition expectedValue trainerCommentsUpdated distanceCode shortCarRecord shortRecord carRecord carRecordType carRecordMonte".split()
RUNNER_FIELDS += 'driverShortFirstName originalDriverId originalDriverFirstName originalDriverLastName originalDriverShortFirstName ownerName winOdds2'.split()
RUNNER_FIELDS += 'finishing placementExpectations hasEquipmentChanges equipmentChangesText'.split()
BOOLEAN_FIELDS = frozenset('absent canceled hasPublishedResults monte finnishTrack totoResultsReady publishFree isFreeToPublish gallop hasEquipmentChanges carRecordMonte'.split())


def source_field_inventory(kind, payload):
    """Inventory names only, including nested properties; never archive excluded values."""
    kept = {
        'calendar': {'raceDate', 'events', *('events.'+k for k in MEETING_FIELDS)},
        'races': {'race', *('race.'+k for k in RACE_FIELDS), 'race.totoTypes','gameTypes','intermediateTime'},
        'runners': set(RUNNER_FIELDS),
        'profile': {'id', *PROFILE_TEXT_FIELDS, 'birthDateAccurate', 'dead',
                    *PROFILE_EXTRA_FIELDS, 'blup', *('blup.'+k for k in BLUP_FIELDS),
                    'sire', 'sire.id', 'sire.name', 'dam', 'dam.id', 'dam.name',
                    'photo', *('photo.'+k for k in PHOTO_FIELDS)},
    }[kind]
    found = {}
    def visit(value, prefix=''):
        if isinstance(value, list):
            for item in value:
                visit(item, prefix)
        elif isinstance(value, dict):
            for key, child in value.items():
                name = prefix+key
                found[name] = int(name in kept)
                visit(child, name+'.')
    visit(payload)
    return found


def selected(record, fields):
    if not isinstance(record, dict):
        raise SchemaError("Expected a record object")
    result = {}
    for key in fields:
        if key in record:
            value = record[key]
            if key in BOOLEAN_FIELDS and not isinstance(value, bool):
                raise SchemaError(f'Expected a boolean for {key}')
            if value is not None and not isinstance(value, (str, bool, int, float)):
                raise SchemaError(f"Unexpected structure for {key}")
            result[key] = value
    return result


def identity(record, day, track=None, number=None):
    if record.get("date") != day:
        raise SchemaError("Record date does not match the requested day")
    if track is not None and record.get("trackCode") != track:
        raise SchemaError("Record track does not match the requested meeting")
    if number is not None and str(record.get("startNumber")) != str(number):
        raise SchemaError("Record race does not match the requested race")


def normalize(kind, payload, context):
    """Validate complete responses and retain only research-relevant fields."""
    if kind == 'profile':
        return [normalize_profile(payload, context['id'])]
    if not isinstance(payload, list):
        raise SchemaError("Expected an array, not an error object or another schema")
    day = context["date"]
    output = []
    seen = set()
    scratched = {}
    duplicate_participant = False
    for item in payload:
        if not isinstance(item, dict):
            raise SchemaError("Expected record objects")
        if kind == "calendar":
            if item.get("raceDate") != day or not isinstance(item.get("events"), list):
                raise SchemaError("Unexpected calendar structure")
            for event in item["events"]:
                record = selected(event, MEETING_FIELDS)
                identity(record, day)
                if not isinstance(record.get("finnishTrack"), bool):
                    raise SchemaError("Missing Finnish-track indicator")
                if not record["finnishTrack"]:
                    continue
                track = record.get("trackCode")
                if not isinstance(track, str):
                    raise SchemaError("Missing track code")
                identifier(track)
                if track in seen:
                    raise SchemaError("Duplicate meeting in calendar")
                seen.add(track)
                output.append(record)
        elif kind == "races":
            record = selected(item.get("race"), RACE_FIELDS)
            for source,key in ((item['race'],'totoTypes'),(item,'gameTypes')):
                value = source.get(key)
                if value is not None and (not isinstance(value,list) or not all(isinstance(v,str) for v in value)):
                    raise SchemaError(f'Expected a list of game names for {key}')
                if key in source:
                    record[key] = value
            if 'intermediateTime' in item:
                record.update(selected(item,['intermediateTime']))
            identity(record, day, context["track"])
            if record.get("startNumber") is None:
                raise SchemaError("Missing race number")
            record["startNumber"] = identifier(record["startNumber"])
            if record["startNumber"] in seen:
                raise SchemaError("Duplicate race number")
            seen.add(record["startNumber"])
            output.append(record)
        elif kind == "runners":
            record = selected(item, RUNNER_FIELDS)
            # Missing/null means no source code, not a field lost by an old importer.
            code = item.get('disqualifiedCode')
            if code is not None and not isinstance(code, str):
                raise SchemaError('Expected text for disqualifiedCode')
            record['disqualifiedCode'] = code
            if 'absent' not in record:
                raise SchemaError('Missing scratch indicator')
            record['startNumber'] = identifier(record.get('startNumber'))
            identity(record, day, context["track"], context["number"])
            horse_id = record.get("horseId")
            if isinstance(horse_id, bool) or not isinstance(horse_id, (str, int)) or not re.fullmatch(r"\d+", str(horse_id)):
                raise SchemaError("Missing or invalid horse ID")
            record["horseId"] = str(horse_id)
            program = record.get('programNumber')
            if isinstance(program, bool) or not isinstance(program, (str, int)) or not re.fullmatch(r'\d+', str(program)):
                raise SchemaError('Missing or invalid participant number')
            if not isinstance(record.get("horseName"), str):
                raise SchemaError("Missing participant number or horse name")
            record["programNumber"] = str(record["programNumber"])
            for key in ("driverId", "trainerId", "originalDriverId"):
                if record.get(key) is not None:
                    record[key] = str(record[key])
            if record["programNumber"] in seen:
                if record != scratched.get(record["programNumber"]):
                    # Check the remaining rows for other schema errors before classifying the field.
                    duplicate_participant = True
                continue
            seen.add(record["programNumber"])
            if record['absent'] is True:
                scratched[record["programNumber"]] = record
            output.append(record)
        else:
            raise SchemaError("Unknown job kind")
    if duplicate_participant:
        raise DuplicateParticipant("Duplicate participant number")
    return output


def normalize_profile(payload, expected_id):
    if not isinstance(payload, dict) or horse_id(payload.get('id')) != horse_id(expected_id):
        raise SchemaError('Profile identity does not match request')
    result = {'id': horse_id(payload['id'])}
    # Names only: no contact, chip, laboratory, vaccination or free-text fields.
    for key in PROFILE_TEXT_FIELDS:
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise SchemaError(f'Expected text for {key}')
        result[key] = value.strip() if value and value.strip() not in ('-', '—') else None
    result.update(selected(payload,PROFILE_EXTRA_FIELDS))
    if result.get('trainerId') is not None:
        result['trainerId'] = str(result['trainerId'])
    if payload.get('blup') is not None:
        result['blup'] = selected(payload['blup'],BLUP_FIELDS)
    if not result['name']:
        raise SchemaError('Missing horse name')
    if result['birthDate']:
        iso_date(result['birthDate'])
    for key in ('birthDateAccurate', 'dead'):
        if key in payload and not isinstance(payload[key], bool):
            raise SchemaError(f'Expected a boolean for {key}')
        result[key] = payload.get(key)
    for relation in ('sire', 'dam'):
        parent = payload.get(relation)
        if parent is None:
            result[relation] = None
            continue
        if not isinstance(parent, dict):
            raise SchemaError('Expected parent object')
        name = parent.get('name')
        if name is not None and not isinstance(name, str):
            raise SchemaError('Invalid parent name')
        parent_id = parent.get('id')
        # Blank/zero source placeholders do not create identities or jobs.
        parent_id = None if parent_id in (None, '', '-', '0', 0) and not isinstance(parent_id, bool) else horse_id(parent_id)
        if parent_id == result['id']:
            raise SchemaError('Horse cannot be its own parent')
        result[relation] = {'id': parent_id, 'name': name.strip() if name and name.strip() not in ('-', '—') else None}
    photo = payload.get('photo')
    if photo is not None:
        if not isinstance(photo, dict):
            raise SchemaError('Expected photo metadata object')
        if 'photoExist' in photo and not isinstance(photo['photoExist'], bool):
            raise SchemaError('Expected boolean photoExist')
        if photo.get('photoUrl') is not None and not isinstance(photo['photoUrl'], str):
            raise SchemaError('Expected text photoUrl')
        # Source metadata only. Do not load arbitrary URLs while browsing profiles.
        result['photo'] = selected(photo,PHOTO_FIELDS)
        if photo.get('photoExist') and photo.get('photoUrl'):
            horse_photo_path(result['id'],photo['photoUrl'])
    return result
