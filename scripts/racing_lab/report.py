"""Build the offline Finnish report from aggregates. No starter-level data or external assets."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent


def payload(root, assessment, archive, development, weather):
    def read(name):
        return json.loads((root / (name + '.json')).read_text(encoding='utf-8'))

    score = read(assessment)
    trials = read(development)
    del trials['models']
    old = read('podium')
    coverage = read('coverage')
    profile = read('relatives')['complete']
    research = {
        key: {k: v['all']['hit'] for k, v in values.items()}
        for key, values in read('final-probes').items()
        if key in ('current', 'network')
    }
    location = 'recent-weather/' if weather else ''
    estimates = read(location + ('matched' if weather else 'weather-score'))
    conditions = read(location + 'weather-results')
    score['groups'] = {k: v for k, v in score['groups'].items() if not k.startswith('venue_')}
    score['paired_groups'] = {k: v for k, v in score['paired_groups'].items() if not k.startswith('venue_')}
    result = dict(
        test=score,
        archive=read(archive),
        research=trials,
        probes=research,
        coverage=dict(counts=coverage['counts'], subsets=coverage['years']['all'], pre=coverage['pre']),
        previous={
            k: old['recent/' + k] for k in ('win/paired', 'win/market', 'podium/paired', 'podium/market')
        },
        profile=profile,
        weather=dict(horses=conditions['horses'], recent=conditions['recent']),
        estimates=dict(
            n=estimates['n'],
            tests={k: estimates['tests'][k] for k in ('expected_matched', 'equal_history')},
            change=estimates['head_to_head']['equal_history_expected_matched']['hit'],
        ),
    )
    if not weather:
        result['cadence'] = read('cadence-results')
        result['refresh'] = read('refresh-results')
        if result['refresh']['fixed']['all'] != score['all']['model']['win']:
            raise ValueError('Refresh baseline must reproduce the selected model')
        result['speed'] = {
            k: read('cpu-' + k + '-speed') for k in ('small', 'main', 'portable', 'six', 'final')
        }
        result['comparison'] = read('win-comparison')
        measured = [*result['speed'].values(), *result['comparison'].values()]
        if len({(v['races'], v['starters'], v['field']['n'], v['batch']['n']) for v in measured}) != 1:
            raise ValueError('Speed samples must cover the same cards and repeat counts')
        for key in ('leader', 'expanded'):
            if result['archive'].get('families'):
                other = 'net' if key == 'leader' else 'cat'
                if result['archive']['families']['recent'][other] != score['all'][key]['win']:
                    raise ValueError('Historical and recent scores must agree')
        result['replay'] = read('cpu-stable-inference')
        result['timing'] = read('time-audit')
        if result['timing']['evidence']['matched']['all']['model'] != score['card_check']['current']['model']:
            raise ValueError('Timing analysis must use the same fields and forecasts')
        result['rebuild'] = read('cpu-parity')
        if (result['rebuild']['fields'], result['rebuild']['starters']) != (
            result['speed']['final']['races'],
            result['speed']['final']['starters'],
        ):
            raise ValueError('CPU rebuild and scoring benchmarks must cover the same cards')
        if (root / 'controls-summary.json').is_file():
            controls = read('controls-summary')
            ref = score['head_to_head']['development']['net']
            if controls['n'] != ref['n'] or controls['winners'][0] != ref['hits']:
                raise ValueError('Removal controls must use the original development model')
            result['controls'] = controls
        if (root / 'cpuSixBounded/six_16.json').is_file():
            cpu = read('cpuSixBounded/six_16')
            result['training'] = dict(seconds=cpu['seconds'], **cpu['metrics'])
        if (root / 'cpuSixFull/six_16.json').is_file():
            trial = read('cpuSixFull/six_16')
            if trial['first'] != coverage['years']['all']['n'] or trial['metrics'] is not None:
                raise ValueError('Expected training on the complete archive with open cards held back')
            result['full_training'] = dict(n=trial['first'], seconds=trial['seconds'])
        if (root / 'stability.json').is_file():
            sensitivity = read('stability')
            if (
                sensitivity['corrected']['model']['before'] != score['all']['model']['win']
                or sensitivity['corrected']['model']['after']
                != read('clean-assessment')['all']['model']['win']
            ):
                raise ValueError('Repeated training must reproduce the correct reference fits')
            result['stability'] = sensitivity
        if (root / 'guidance-summary.json').is_file():
            pilot = read('guidance-summary')
            if pilot['n'] != trials['n']:
                raise ValueError('Distillation belongs to the development period')
            result['guidance'] = pilot
        if (root / 'tree-memory.json').is_file():
            comparison = read('tree-memory')
            if comparison['baseline']['all'] != result['stability']['corrected']['cat_fit']['after']:
                raise ValueError('Tree history comparison needs the same refitted baseline')
            result['tree_memory'] = comparison
        if (root / 'cpu-comparison.json').is_file():
            comparison = read('cpu-comparison')
            for key, group in [('leader', 'net'), ('expanded', 'cat')]:
                dev = comparison['fit']['all'][key]['scores']
                test = comparison['test']['all'][key]['scores']
                if dev != score['head_to_head']['development'][group] or test != score['all'][key]['win']:
                    raise ValueError('CPU benchmark differs from the original reference')
            if comparison['fit']['all']['cpu']['hits'] != result['training']['hits']:
                raise ValueError('Expected the same packed CPU development forecast')
            result['cpu_comparison'] = comparison
        if (root / 'streaming.json').is_file():
            stream = read('streaming')
            if (
                stream['sport']['before']['peak_bytes'] != result['rebuild']['stages']['peak_bytes']
                or len({v['rows'] for v in stream.values()}) != 1
            ):
                raise ValueError('Changed memory benchmark or number of starters')
            result['stream'] = stream
        result['check'] = read('asof')
        result['excluded'] = coverage['excluded']
        source = read('source-counts')
        if sum(coverage['excluded'].values()) + coverage['years']['all']['n'] != source['total']:
            raise ValueError('Inventory and capture field counts disagree')
        result['weights'] = len(read('locked')['fit']['net'])
        if (
            coverage['years']['recent']['n'] != score['n']
            or result['replay']['settled'] != coverage['years']['all']['n']
            or result['archive']['aggregate']['n'] + result['archive']['warmup']
            != coverage['years']['all']['n']
        ):
            raise ValueError('Check archive and held-out periods')
    return result


def page(data):
    raw = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
    source = (HERE / 'report.html').read_text(encoding='utf-8')
    for section, value in [
        ('STYLE', (HERE / 'report.css').read_text(encoding='utf-8')),
        ('CODE', (HERE / 'report.mjs').read_text(encoding='utf-8')),
        ('DATA', raw.replace('<', r'\u003c')),
    ]:
        marker = '<!--' + section + '-->'
        if source.count(marker) != 1:
            raise ValueError('Report template and data disagree')
        source = source.replace(marker, value)
    return source


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--assessment', default='assessment')
    parser.add_argument('--archive', default='history-favourites')
    parser.add_argument('--development', default='development')
    parser.add_argument('--pilot', action='store_true', help='Use the development and short-weather results')
    args = parser.parse_args()
    data = payload(args.folder, args.assessment, args.archive, args.development, args.pilot)
    with args.output.open('x', encoding='utf-8') as out:
        out.write(page(data))
    print(args.output, args.output.stat().st_size)
