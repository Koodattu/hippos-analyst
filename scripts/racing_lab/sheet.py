"""Private, offline programme and winner probabilities for a previously frozen set of cards."""

import argparse
import json
from datetime import datetime
from html import escape
from itertools import groupby
from pathlib import Path
from zoneinfo import ZoneInfo

from hippos_analyst import tracks
from . import podium, prospective

MODELS = {'ready': 'Uusi', 'ready-six': 'Verkko', 'ready-expanded': 'Laaja CB', 'ready-incumbent': 'Nykyinen'}
BREEDS = {
    'A_PONIT': 'A-ponit',
    'B_PONIT': 'B-ponit',
    'SUOMENHEVOSET': 'Suomenhevoset',
    'KYLMAVERISET': 'Kylmäveriset',
    'LAMMINVERISET': 'Lämminveriset',
}
FORMS = {'TASOITUSAJO': 'Tasoitusajo', 'RYHMALAHTO': 'Ryhmäajo', 'LINJALAHTO': 'Linjalähtö'}
HERE = Path(__file__).parent


def clock(seconds):
    return datetime.fromtimestamp(seconds, ZoneInfo('Europe/Helsinki'))


def percent(p):
    return f'{p * 100:.1f} %'.replace('.', ',')


def race_line(card, details):
    p = card['win']
    top = {k: podium.best(v) for k, v in p.items()}
    picks = top['ready']
    programs = [escape(str(n)) for n in card['programs']]
    number = escape(str(card['key'][2]))
    info = ''
    if details:
        row = details[tuple(card['key'])]
        if (
            row['signature'] != card['signature']
            or row['numbers'] != card['programs']
            or not row.get('unlabelled')
        ):
            raise ValueError('Field changed since the forecast')
        if row['kind'] == 'PONI':
            number += '<span class="counts">Poni</span>'
        discipline = 'Monté · ' if row['monte'] else ''
        info = (
            f'<p class="small">{discipline}{BREEDS[row["breed"]]} · '
            f'{FORMS[row["form"]]} · {int(row["distance"])} m</p>'
        )
    at = clock(card['scheduled']).strftime('%H.%M')
    headline = ' / '.join(programs[i] for i in sorted(picks))
    same = sum(c == picks for c in top.values())

    def row(i):
        cells = []
        for k in MODELS:
            value = percent(p[k][i])
            if i in top[k]:
                value = f'<strong class="pos"><span class="sr">Ykkösvalinta </span>{value}</strong>'
            cells.append(f'<td>{value}</td>')
        return f'<tr><th scope="row">{programs[i]}</th>{"".join(cells)}</tr>'

    content = ''.join(row(i) for i in sorted(range(len(programs)), key=lambda i: -p['ready'][i]))
    labels = ''.join(f'<th scope="col">{v}</th>' for v in MODELS.values())
    return f"""<details>
    <summary class="selection">
      <span><span class="sr">Lähtö </span>{number}</span><span>{at}</span>
      <span class="num"><span class="sr">Uuden mallin valinta </span>{headline}</span>
      <span>{percent(max(p['ready']))}</span><span aria-label="Sama valinta {same} mallilla neljästä">{same}/4</span>
      <i aria-hidden="true"></i>
    </summary>{info}
    <table><caption class="sr">Lähtö {number} · voittomahdollisuudet lähtönumeroittain</caption>
    <thead><tr><th scope="col">Nro</th>{labels}</tr></thead><tbody>{content}</tbody></table>
    </details>"""


def render(record, details=None):
    fields = prospective.validate(record)
    if set(record['models']) != set(MODELS):
        raise ValueError('Expected the four comparison models')
    rows = sorted(fields.values(), key=lambda g: (g['key'][:2], g['scheduled']))
    groups, nav = [], []
    for i, ((day, track), items) in enumerate(groupby(rows, lambda g: tuple(g['key'][:2]))):
        label = escape(tracks.FACTS.get(track, {}).get('name') or str(track))
        day = datetime.fromisoformat(day)
        date = f'{day.day}.{day.month}.'
        nav.append(f'<a href="#day{i}">{date} {label}</a>')
        groups.append(f"""<article id="day{i}" class="card lead">
        <h2>{date} {label}</h2>
        <div class="selection headings"><span>Lähtö</span><span>Klo</span>
          <span>Valinta</span><span>Voitto</span><span>Sama</span><span></span></div>
        {''.join(race_line(g, details) for g in items)}</article>""")
    common = (HERE / 'report.css').read_text(encoding='utf-8')
    css = (HERE / 'sheet.css').read_text(encoding='utf-8')
    when = clock(record['issued']).strftime('%d.%m.%Y klo %H.%M')
    captured = clock(record['captured']).strftime('%d.%m.%Y klo %H.%M')
    return f"""<!doctype html><html lang="fi"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="referrer" content="no-referrer"><link rel="icon" href="data:,">
    <title>Tallennetut ennusteet · Hippos Analyst</title><style>{common}{css}</style></head>
    <body><header><div class="wrap mast"><span class="brand">Hippos Analyst</span>
      <nav aria-label="Ravipäivät">{''.join(nav)}</nav></div></header>
    <main class="wrap"><section><div class="intro">
      <div><p class="eyebrow">Koe-ennusteet · {len(rows)} lähtöä</p><h1>Tallennetut valinnat</h1></div>
      <p class="intro-text">Ennusteet tehtiin {when} Suomen aikaa. Lähtötiedot on tallennettu {captured}.
      Myöhemmät muutokset ja poisjäännit eivät näy tässä.</p></div>
      <p class="explain"><strong>Valinta</strong> näyttää uuden mallin suosikin numeron ja
      <strong>Voitto</strong> sen voittomahdollisuuden. <strong>Sama</strong> kertoo, kuinka moni malli valitsi saman hevosen.</p>
      <p class="explain">Avaa lähtö nähdäksesi jokaisen hevosen arviot. Mallin ykkösvalinta on <strong class="pos">lihavoitu</strong>.</p>
      <div class="meetings">{''.join(groups)}</div>
      <div class="card lower"><h2>Mallit</h2>
      <p><strong>Uusi</strong> yhdistää neljän neuroverkon ja päätöspuiden arviot.
      <strong>Verkko</strong> on niistä yksi, kuusi rinnakkaista arviota tekevä neuroverkko.
      <strong>Laaja CB</strong> on syvempi CatBoost laajemmilla lähtötiedoilla.
      <strong>Nykyinen</strong> on palvelun CatBoost-menetelmä uudelleen opetettuna.</p>
      <p>Kaikki mallit käyttivät samaa kilpailuhistoriaa. Näiden lähtöjen kertoimia tai tuloksia ei käytetty.
      Arviot perustuvat osin samoihin tietoihin, joten yksimielisyys ei takaa osumaa.</p>
      </div></section></main>
    <footer class="wrap">Ravitiedot · Suomen Hippos</footer></body></html>"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('record', type=Path)
    parser.add_argument('digest')
    parser.add_argument('output', type=Path)
    parser.add_argument('--fields', type=Path, help='Add race types and distances from the original capture')
    args = parser.parse_args()
    if prospective.digest(args.record) != args.digest:
        parser.error('Forecast file changed')
    details = None
    record = json.loads(args.record.read_text())
    if args.fields:
        from .dataset import Dataset

        data = Dataset(args.fields)
        if data.info['source'] != record['source'] or data.info['captured'] != record['captured']:
            parser.error('Different forecast capture')
        details = {tuple(r['key']): r for r in data.races if r.get('unlabelled')}
        if not details:
            parser.error('No open cards')
    html = render(record, details)
    with args.output.open('x', encoding='utf-8') as out:
        out.write(html)
    print(args.output, args.output.stat().st_size)
