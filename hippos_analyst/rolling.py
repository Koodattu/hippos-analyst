"""Event-time race features. Only observe results AFTER scoring an entire Finnish date."""

import math
from collections import defaultdict, deque
from datetime import date
from itertools import groupby

from . import prediction_features as f, race_results

BREEDS = ('LAMMINVERISET', 'KYLMAVERISET', 'SUOMENHEVOSET', 'A_PONIT', 'B_PONIT')
STARTS = ('RYHMALAHTO', 'TASOITUSAJO', 'LINJALAHTO')
KINDS = ('TOTO', 'LOUNAS', 'PAIKALLIS', 'PONI')


def supported(race):
    breed, kind = race.get('eventType'), race.get('startType')
    return (kind in KINDS and breed in BREEDS and (kind == 'PONI') == (breed in BREEDS[3:])
            and race.get('startForm') in STARTS and type(race.get('monte')) is bool)


def division(race):
    return race['eventType'], race['monte']


def reason(group):
    if not supported(group['race']):
        return 'unsupported_type'
    return f.result_reason(group['race'], group['entries'], check_type=False)


def valid_identity(value):
    return str(value or '').strip() not in ('', '0')


def pair_keys(div, entry):
    horse, driver, trainer = (entry.get(k) for k in ('horseId','driverId','trainerId'))
    for role, left, right in (('hd',horse,driver),('dt',driver,trainer),('ht',horse,trainer)):
        yield (div,role,str(left),str(right)) if valid_identity(left) and valid_identity(right) else None


class Form:
    __slots__ = ('count', 'wins', 'last', 'rating', 'earnings')

    def __init__(self):
        self.count = self.wins = self.rating = self.earnings = 0
        self.last = deque(maxlen=10)

    def inputs(self, day, distance, start):
        recent = list(self.last)[-5:]
        n = len(recent)
        times = [r[4] for r in self.last if r[4] and r[5] == start and abs(r[6]-distance) <= 200]
        prices = [r[7] for r in recent if r[7] is not None]
        return [
            self.rating, self.count, (self.wins+1)/(self.count+10),
            day-recent[-1][0] if n else -1, sum(r[1] for r in recent),
            sum(r[2] for r in recent)/n if n else -1, recent[-1][2] if n else -1,
            sum(r[3] for r in recent)/n if n else -1,
            min(times) if times else -1, sum(times)/len(times) if times else -1, len(times),
            sum(prices)/len(prices) if prices else -1, prices[-1] if prices else -1,
            self.earnings/max(1,self.count), sum(r[8] for r in recent)/max(1,n),
            recent[-1][8] if n else -1,
        ]


class History:
    def __init__(self):
        self.horses = defaultdict(Form)
        self.people = defaultdict(lambda: deque(maxlen=100))
        self.pairs = {}

    def inputs(self, group, day):
        race = group['race']
        div = division(race)
        start = race['startForm']
        rows = []
        for e in group['starters']:
            distance = f.number(e.get('distance'))
            # No current odds, results, earnings, records, equipment changes or provider ratings.
            row = [f.number(e.get('lane')), distance, distance-f.number(race.get('baseDistance')),
                   len(group['starters']), STARTS.index(start), int(div[1]), BREEDS.index(div[0])]
            row += self.horses[div,str(e['horseId'])].inputs(day, distance, start)
            for role in ('driverId','trainerId'):
                identity = e.get(role)
                history = self.people.get((div,role,str(identity)), ()) if valid_identity(identity) else ()
                row.extend([len(history),(2+sum(history))/(20+len(history))])
            row.append(KINDS.index(race['startType']))
            rows.append(row)
        # Compare form with this opposition, omitting missing values from each reference.
        for i in (7,9,12,15,16,18,19,21,24,26):
            values = [row[i] for row in rows if i == 7 or row[i] >= 0]
            mean = sum(values)/max(1,len(values))
            for row in rows:
                row.append(row[i]-mean if i == 7 or row[i] >= 0 else -999)
        for row,entry in zip(rows,group['starters'],strict=True):
            for key in pair_keys(div,entry):
                n,wins = self.pairs.get(key,(0,0))
                row.extend([n,(wins+1)/(n+10)])
        return rows

    def observe(self, group, day):
        race, entries = group['race'], group['starters']
        div = division(race)
        forms = [self.horses[div,str(e['horseId'])] for e in entries]
        mean = sum(h.rating for h in forms)/len(forms)
        odds = [f.number(e.get('winOdds')) for e in entries]
        book = sum(1/o for o in odds) if min(odds)>0 else None
        for e,h,odd in zip(entries,forms,odds):
            place = race_results.outcome(e)['place']
            win = int(place == 1)
            finish = ((place or len(entries))-1)/(len(entries)-1)
            prize = max(0, f.number(e.get('price')))
            # Smooth the fraction of opponents beaten relative to prior field strength.
            h.rating += .5*(1-finish-1/(1+math.exp(mean-h.rating)))
            h.wins += win
            h.count += 1
            h.earnings += prize
            h.last.append((day,win,finish,race_results.galloped(e),
                           f.kilometre_seconds(e.get('kilometerTime')) if place else None,
                           race['startForm'], f.number(e.get('distance')), 1/odd/book if book else None, prize))
            for role in ('driverId','trainerId'):
                if valid_identity(e.get(role)):
                    self.people[div,role,str(e[role])].append(win)
            for key in pair_keys(div,e):
                if key:
                    n,wins = self.pairs.get(key,(0,0))
                    self.pairs[key] = (n+1,wins+win)


def stream(groups, select, excluded=None, *, history=None):
    """The input must be ordered by date, including unselected prior races."""
    if history is None:
        history = History()
    previous = ''
    for key, batch in groupby(groups, lambda g:g['key'][0]):
        if key <= previous:
            raise ValueError('Unordered race dates')
        previous = key
        day = date.fromisoformat(key).toordinal()
        settled = []
        for g in batch:
            g['reason'] = reason(g)
            if excluded is not None:
                excluded[g['reason'] or 'eligible'] += 1
            g['starters'] = [e for e in g['entries'] if not e.get('absent')]
            if not g['reason']:
                settled.append(g)
            if select(g):
                g['x'] = history.inputs(g, day)
                yield g
        for g in settled:
            history.observe(g, day)
