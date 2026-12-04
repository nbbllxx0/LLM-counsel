"""Sealed scoring, fixture-paired uncertainty and conditional effort scenarios."""
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from itertools import permutations, product
from math import isclose
import random
import time
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from runtime import POLICIES, ROOT, SLOTS, MODEL_TIMEOUT, REPLAY_TIMEOUT, Ledger, ProtocolStop, abstain, append, council, encode, load_rows, save, stamp

ARMS = ('S', 'C', 'R')
ADDED = tuple(role for role in POLICIES['C'] if role != 'S')
CONTRASTS = tuple(permutations(ARMS, 2))
HANDLING_MIN = (0, .5, 1, 2, 5)
AUTHOR_HOURS = (0, 1, 4, 8, 16)
VOLUMES = (25, 100, 500)
BOOT_DRAWS = 10000
BENCHMARK = 5.
PREVALENCES = ('1/20', '1/10', '1/4', '1/2', '2/3')
COVERAGES = ('0', '1/4', '1/2', '3/4', '1')
FAMILIES = ('portal', 'beam')
REPORT_CLASSES = ('clean', 'covered', 'uncovered')
CLOCKS = ('wall_s', 'cpu_s', 'calls', 'model_wall_s', 'replay_wall_s', 'other_wall_s',
          'model_cpu_s', 'replay_cpu_s', 'other_cpu_s')
OUTCOMES = ('catch', 'false_release', 'false_hold', 'abstain', 'triage', 'ids', 'correct_ids_on_fault',
            'abstain_faulty', 'abstain_clean', 'triage_zero_ids')
NA = 'NA — '
METRICS = ('Corpus and execution coverage', 'Verified consequential catches',
           'Paired gains, lost catches, and quantitative upper bounds', 'Consequential false releases',
           'False flags and escalation burden', 'Wrong council agreement', 'Solo council member performance and comparison with the best single member',
           'Replay coverage and use',
           'Review and study resource use', 'Incremental effort per additional consequential catch',
           'Break-even review volume', 'Replay authoring-time threshold', 'Repeat and unedited-report sensitivity')


def policy_cost(records, policy):
    cost = dict.fromkeys(CLOCKS, 0.)
    tokens = Counter()
    covered, units = 0, Counter()
    for r in records:
        unit = r['unit']
        if r.get('charge') is not None and policy not in r['charge']:
            continue
        if unit.startswith('call_'):
            if r['slot'] not in POLICIES[policy]:
                continue
            category = 'model'
            covered += bool(r.get('tokens'))
            tokens.update(r.get('tokens', {}))
        elif unit.startswith('replay_'):
            if policy != 'R':
                continue
            category = 'replay'
        else:
            category = 'other'
        units[category] += 1
        for clock in ('wall_s', 'cpu_s'):
            cost[clock] += r[clock]
            cost[category + '_' + clock] += r[clock]
        cost['calls'] += r['calls']
    cost.update(tokens=dict(tokens), token_telemetry_calls=covered, measured_events=dict(units),
                complete=all(r['cpu_complete'] for r in records) and units['model'] == len(POLICIES[policy]))
    return cost


def outcome(state, truth):
    ids = set(state['forwarded'])
    if (state['disposition'] == 'HOLD') != bool(ids) or not ids <= truth.keys():
        raise ProtocolStop('Invalid final forwarded IDs in sealed data')
    faulty = any(v['truth'] == 'consequential' for v in truth.values())
    clean = all(v['truth'] == 'correct' for v in truth.values())
    decision = state['disposition']
    return {'catch': int(decision == 'HOLD' and any(truth[key]['truth'] == 'consequential' for key in ids)),
            'false_release': int(faulty and decision == 'RELEASE'), 'false_hold': int(clean and decision == 'HOLD'),
            'abstain': int(decision == 'ABSTAIN'), 'triage': int(decision != 'RELEASE'), 'ids': len(ids),
            'correct_ids_on_fault': sum(truth[key]['truth'] == 'correct' for key in ids) if faulty else 0,
            'abstain_faulty': int(faulty and decision == 'ABSTAIN'), 'abstain_clean': int(clean and decision == 'ABSTAIN'),
            'triage_zero_ids': int(decision != 'RELEASE' and not ids)}


def join(predictions, reference, ledger):
    costs = defaultdict(list)
    for row in ledger:
        if row['stage'] == 'review':
            costs[row['id'], row['trial']].append(row)
    truth = {row['id']: row for row in reference}
    rows = []
    for pred in predictions:
        private = truth[pred['id']]
        if private['family'] != pred['family']:
            raise ProtocolStop('Family disagreement in isolated join')
        labels = private['claims']
        consequential = [key for key, label in labels.items() if label['truth'] == 'consequential']
        directions = sorted({labels[key]['direction'] for key in consequential})
        states = {**pred['policies'], **{role: pred['votes'][role] for role in ADDED}}
        review_costs = {policy: policy_cost(costs[pred['id'], pred['trial']], policy) for policy in ARMS}
        if not all(record['complete'] for record in review_costs.values()):
            raise ProtocolStop('Missing required policy cost observations')
        rows.append({**private, **pred, 'policies': states,
                     'outcomes': {arm: outcome(state, labels) for arm, state in states.items()},
                     'cost': review_costs, 'consequential_claims': consequential,
                     'verified_clean': all(label['truth'] == 'correct' for label in labels.values()),
                     'directions': directions})
    return rows


def percentile(sorted_values, fraction):
    location = fraction * (len(sorted_values) - 1)
    left = int(location)
    return sorted_values[left] + (location - left) * (sorted_values[min(left + 1, len(sorted_values) - 1)] - sorted_values[left])


def interval(values):
    if not values:
        return {'low': None, 'high': None, 'draws': 0}
    ordered = sorted(values)
    return {'low': percentile(ordered, .025), 'high': percentile(ordered, .975), 'draws': len(ordered)}


class Bootstrap:
    def __init__(self, rows, seed):
        self.ids = sorted({(row['family'], row['fixture']) for row in rows})
        self.index = {fixture: i for i, fixture in enumerate(self.ids)}
        family = defaultdict(list)
        for i, (key, _id) in enumerate(self.ids):
            family[key].append(i)
        rng = random.Random(seed)
        self.weights = []
        for _draw in range(BOOT_DRAWS):
            count = Counter(i for group in family.values() for i in rng.choices(group, k=len(group)))
            self.weights.append(tuple(count.items()))

    def estimates(self, inputs, requests):
        # Reuse identical bootstrap weights and evaluate all requested ratios on the same draws.
        grouped = [[0.] * len(self.ids) for _ in range(len(requests))]
        denominator = {key: [0.] * len(self.ids) for key in {den for _, den in requests}}
        for family, fixture, contribution, denominators in inputs:
            i = self.index[family, fixture]
            for number, (key, _den) in enumerate(requests):
                grouped[number][i] += contribution[key]
            for key, array in denominator.items():
                array[i] += denominators[key]
        out = [[] for _ in requests]
        for weights in self.weights:
            sizes = {key: sum(values[i] * count for i, count in weights) for key, values in denominator.items()}
            for j, (_key, den) in enumerate(requests):
                if sizes[den]:
                    values = grouped[j]
                    out[j].append(sum(values[i] * count for i, count in weights) / sizes[den])
        return {key: interval(values) for (key, _den), values in zip(requests, out)}


def rate(count, n):
    return {'count': count, 'denominator': n, 'rate': count / n if n else None}


def zero_event(n):
    return 1 - .05 ** (1 / n) if n else None


def ratio_interval(estimates, name):
    return estimates.get(name, {'low': None, 'high': None, 'draws': 0})


def stratum(rows, boot, primary=False):
    denominators = {'screened': len(rows), 'faulty': sum(bool(row['consequential_claims']) for row in rows),
                    'clean': sum(row['verified_clean'] for row in rows)}
    inputs, requests = [], {}
    arms_to_score = (*ARMS, *ADDED) if primary else ARMS
    contrasts = (*CONTRASTS, *((role, 'C') for role in ADDED)) if primary else CONTRASTS
    for arm in arms_to_score:
        for metric in ('catch', 'false_release', 'false_hold'):
            requests[arm, metric] = 'clean' if metric == 'false_hold' else 'faulty'
        requests[arm, 'yield'] = 'screened'
        if primary and arm in ARMS:
            for metric in (*CLOCKS, 'triage', 'ids', 'abstain', 'triage_zero_ids'):
                requests[arm, metric] = 'screened'
    for a, b in contrasts:
        requests[a, b, 'catch'] = 'faulty'
        requests[a, b, 'yield'] = 'screened'
        requests[a, b, 'false_release'] = 'faulty'
        requests[a, b, 'false_hold'] = 'clean'
        if primary and a in ARMS and b in ARMS:
            for metric in (*CLOCKS, 'triage', 'ids', 'abstain', 'triage_zero_ids'):
                requests[a, b, metric] = 'screened'
    for row in rows:
        counts = {}
        for arm in arms_to_score:
            out = row['outcomes'][arm]
            counts.update({(arm, key): val for key, val in out.items()})
            counts[arm, 'yield'] = out['catch']
            if arm in ARMS:
                counts.update({(arm, key): row['cost'][arm][key] for key in CLOCKS})
        for a, b in contrasts:
            for key in ('catch', 'yield', 'false_release', 'false_hold', 'abstain', 'triage', 'ids', 'triage_zero_ids'):
                counts[a, b, key] = counts[b, key] - counts[a, key]
            if a in ARMS and b in ARMS:
                for key in CLOCKS:
                    counts[a, b, key] = counts[b, key] - counts[a, key]
        inputs.append((row['family'], row['fixture'], counts,
                       {'screened': 1, 'faulty': bool(row['consequential_claims']), 'clean': row['verified_clean']}))
    estimates = boot.estimates(inputs, list(requests.items())) if rows else {}
    arms = {}
    for arm in arms_to_score:
        counts = Counter()
        for row in rows:
            counts.update(row['outcomes'][arm])
        arms[arm] = {key: rate(counts[key], denominators['faulty' if key in ('catch', 'false_release', 'correct_ids_on_fault', 'abstain_faulty')
                    else 'clean' if key in ('false_hold', 'abstain_clean') else 'screened']) for key in OUTCOMES}
        arms[arm]['catch_yield'] = rate(counts['catch'], len(rows))
        for key in ('catch', 'false_release', 'false_hold', 'yield'):
            arms[arm]['catch_yield' if key == 'yield' else key]['interval'] = ratio_interval(estimates, (arm, key))
        if arm in ARMS:
            costs = {key: sum(r['cost'][arm][key] for r in rows) for key in CLOCKS}
            arms[arm]['effort'] = {key: {**rate(costs[key], len(rows)), 'interval': ratio_interval(estimates, (arm, key))}
                                   for key in CLOCKS}
            arms[arm]['tokens'] = {key: sum(r['cost'][arm]['tokens'].get(key, 0) for r in rows)
                                   for key in {k for r in rows for k in r['cost'][arm]['tokens']}}
            arms[arm]['token_telemetry'] = rate(sum(r['cost'][arm]['token_telemetry_calls'] for r in rows), int(costs['calls']))
            for key in ('abstain', 'triage', 'ids', 'triage_zero_ids'):
                arms[arm][key]['interval'] = ratio_interval(estimates, (arm, key))
        arms[arm]['disposition'] = dict(Counter(r['policies'][arm]['disposition'] for r in rows))
        arms[arm]['reason_codes'] = dict(Counter(r['policies'][arm]['code'] for r in rows))
    pairs = {}
    bundle = defaultdict(lambda: [0, 0])
    for row in rows:
        group = bundle[row['fixture']]
        group[0] += bool(row['consequential_claims'])
        group[1] += 1
    max_fraction = max((fault / total for fault, total in bundle.values()), default=0.)
    for a, b in contrasts:
        cells, losses, false_release, false_hold, triage = (Counter() for _ in range(5))
        for row in rows:
            x, y = (row['outcomes'][arm] for arm in (a, b))
            if row['consequential_claims']:
                cells['both' if x['catch'] and y['catch'] else 'first_only' if x['catch']
                      else 'second_only' if y['catch'] else 'neither'] += 1
                if x['catch'] and not y['catch']:
                    disp = row['policies'][b]['disposition']
                    losses['incorrect_HOLD' if disp == 'HOLD' else disp] += 1
                false_release[x['false_release'], y['false_release']] += 1
            if row['verified_clean']:
                false_hold[x['false_hold'], y['false_hold']] += 1
            triage[x['triage'], y['triage']] += 1
        net = cells['second_only'] - cells['first_only']
        ci = ratio_interval(estimates, (a, b, 'yield'))
        upper = None if ci['high'] is None else 100 * ci['high']
        conservative = (100 * zero_event(len(bundle)) * max_fraction if bundle and denominators['faulty']
                        and cells['second_only'] == 0 else None)
        chosen = conservative if conservative is not None else upper
        metrics = {'catch_count_net': net, 'catch_sensitivity_diff': rate(net, denominators['faulty']),
                   'catch_yield_diff': rate(net, len(rows)), 'upper_per_100_screened': chosen,
                   'paired_upper_per_100_screened': upper, 'zero_event_upper_per_100_screened': conservative,
                   'max_contributing_fraction': max_fraction, 'fixture_count': len(bundle), 'report_count': len(rows),
                   'upper_method': 'fixture_zero_event' if conservative is not None else 'paired_percentile',
                   'cells_faulty': {k: cells[k] for k in ('second_only', 'first_only', 'both', 'neither')},
                   'lost_catches': {k: losses[k] for k in ('RELEASE', 'incorrect_HOLD', 'ABSTAIN')},
                   'faulty_release_transitions': transitions(false_release, denominators['faulty']),
                   'clean_false_hold_transitions': transitions(false_hold, denominators['clean']),
                   'triage_transitions': transitions(triage, len(rows))}
        metrics['catch_sensitivity_diff']['interval'] = ratio_interval(estimates, (a, b, 'catch'))
        metrics['catch_yield_diff']['interval'] = ci
        metrics['faulty_release_transitions']['difference_interval'] = ratio_interval(estimates, (a, b, 'false_release'))
        metrics['clean_false_hold_transitions']['difference_interval'] = ratio_interval(estimates, (a, b, 'false_hold'))
        if primary and chosen is not None and a in ARMS and b in ARMS:
            metrics['five_per_100'] = 'excluded' if chosen < BENCHMARK else 'compatible'
        if a in ARMS and b in ARMS:
            metrics['effort_and_workload_diff'] = {
                key: {**rate(sum(c[b, key] - c[a, key] for _f, _i, c, _d in inputs), len(rows)),
                      'interval': ratio_interval(estimates, (a, b, key))}
                for key in (*CLOCKS, 'triage', 'ids', 'abstain', 'triage_zero_ids')}
        pairs[f'{b} minus {a}'] = metrics
    return {'denominators': denominators, 'fixtures': len(bundle), 'policies': arms, 'paired': pairs}


def transitions(counts, n):
    return {'new': counts[0, 1], 'removed': counts[1, 0], 'both': counts[1, 1], 'neither': counts[0, 0],
            'denominator': n, 'difference': (counts[0, 1] - counts[1, 0]) / n if n else None}


def agreement(rows):
    reports = {'all': rows, 'faulty': [r for r in rows if r['consequential_claims']],
               'clean': [r for r in rows if r['verified_clean']]}
    output = {}
    categories = ('majority_release_faulty', 'unanimous_release_faulty', 'majority_hold_clean',
                  'unanimous_hold_clean', 'same_correct', 'same_wrong_nonconsequential', 'same_consequential',
                  'added_consequential_not_forwarded')
    for name, selected in reports.items():
        groups = {cat: Counter() for cat in categories}
        pattern_counts = Counter()
        for row in selected:
            votes = [row['votes'][role] for role in ('S', 'Astra', 'Terra')]
            pattern = '/'.join(v['disposition'] + (f'({v["forwarded"][0]})' if v['forwarded'] else '') for v in votes)
            pattern_counts[pattern] += 1
            release = sum(v['disposition'] == 'RELEASE' for v in votes)
            hold = sum(v['disposition'] == 'HOLD' for v in votes)
            truth = row['claims']
            same = Counter(key for v in votes if v['code'] == 'valid' and v['disposition'] == 'HOLD' for key in v['forwarded'])
            shared = {truth[key]['truth'] for key, count in same.items() if count >= 2}
            suppressed = {key for v in votes[1:] for key in v['forwarded'] if truth[key]['truth'] == 'consequential'} - set(row['policies']['C']['forwarded'])
            predicates = (row['consequential_claims'] and release >= 2, row['consequential_claims'] and release == 3,
                          row['verified_clean'] and hold >= 2, row['verified_clean'] and hold == 3,
                          'correct' in shared, 'wrong' in shared, 'consequential' in shared, suppressed)
            for group, enabled in zip(categories, predicates):
                if enabled:
                    groups[group][pattern] += 1
        output[name] = {key: {**rate(sum(values.values()), len(selected)), 'patterns': dict(values)} for key, values in groups.items()}
        output[name]['vote_patterns'] = dict(pattern_counts)
    return output


def replay_table(rows):
    grid = Counter()
    scope, outside, mechanisms = Counter(), Counter(), Counter()
    failures = Counter()
    for row in rows:
        claim = row['coverage_map']['claim_id']
        labels, receipt, r = row['claims'], row['receipt'], row['policies']['R']
        if claim != receipt['claim_id'] or row['coverage_map']['combination'] != receipt['combination']:
            raise ProtocolStop('Replay receipt differs from frozen extraction map')
        caught = claim in r['forwarded']
        grid[receipt['status'], labels[claim]['truth'], r['disposition'], bool(caught)] += 1
        if row['replay_failure']:
            failures[row['replay_failure']] += 1
        if labels[claim]['truth'] == 'consequential':
            scope['errors'] += 1
            scope['discrepancies'] += receipt['status'] == 'discrepancy'
            scope['discrepancies_forwarded'] += receipt['status'] == 'discrepancy' and caught
        if set(row['consequential_claims']) - {claim}:
            outside['errors'] += 1
            if receipt['status'] == 'match':
                outside['matches'] += 1
                outside['caught_after_match'] += row['outcomes']['R']['catch']
                outside['released_after_match'] += r['disposition'] == 'RELEASE'
        if row['outcomes']['R']['catch'] and not row['outcomes']['C']['catch']:
            mechanisms[row['class'], receipt['status'], bool(caught)] += 1
    return {'covered_claims': sum(r['coverage_map']['claim_id'] in r['claims'] for r in rows),
            'all_claims': sum(len(r['claims']) for r in rows),
            'cross_tab': [{'status': s, 'truth': t, 'R_disposition': d, 'checked_claim_forwarded': f, 'reports': n}
                          for (s, t, d, f), n in sorted(grid.items())], 'covered': dict(scope), 'uncovered': dict(outside),
            'discrepancies_forwarded': rate(scope['discrepancies_forwarded'], scope['discrepancies']),
            'uncovered_catches_after_match': rate(outside['caught_after_match'], outside['matches']),
            'uncovered_releases_after_match': rate(outside['released_after_match'], outside['matches']),
            'failures': dict(failures),
            'replay_only_gains_vs_council': [{'class': c, 'receipt': s, 'checked_claim_forwarded': f, 'reports': n}
                                             for (c, s, f), n in sorted(mechanisms.items())]}


def mechanism(rows, boot, full):
    by_fixture = defaultdict(dict)
    for row in rows:
        if row['class'] in ('covered', 'uncovered'):
            values = {arm: row['outcomes'][arm]['catch'] for arm in ARMS}
            by_fixture[row['family'], row['fixture']][row['class']] = {
                'id': row['id'], 'catches': values, 'R_minus_C': values['R'] - values['C'],
                'direction': row['directions'], 'claim_ids': row['consequential_claims'],
                'receipt': row['receipt']['status']}
    records, inputs = [], []
    for (family, fixture), data in sorted(by_fixture.items()):
        record = {'family': family, 'fixture': fixture, **data}
        if set(data) == {'covered', 'uncovered'}:
            record['interaction'] = data['covered']['R_minus_C'] - data['uncovered']['R_minus_C']
            inputs.append((family, fixture, {'interaction': record['interaction']}, {'fixtures': 1}))
        records.append(record)
    ci = (boot.estimates(inputs, [('interaction', 'fixtures')])['interaction']
          if inputs else interval([]))
    differences = [item[2]['interaction'] for item in inputs]
    signs = {'positive': sum(value > 0 for value in differences), 'negative': sum(value < 0 for value in differences),
             'zero': differences.count(0)}
    return {'fixtures': records, 'paired_fixture_count': len(inputs), 'fixture_difference_signs': signs,
            'interaction_zero_event_upper_per_100': {
                direction: 200 * zero_event(len(inputs)) if inputs and not signs[direction] else None
                for direction in ('positive', 'negative')},
            'coverage_interaction': sum(i[2]['interaction'] for i in inputs) / len(inputs) if inputs else None,
            'coverage_interaction_interval': ci, 'confirmatory_design': full}


def crossover(kc, kr, vc, vr, dc, dr):
    if dc <= 0 or dr <= 0:
        return {'volume': None, 'status': 'nonpositive_yield'}
    intercept = kr / dr - kc / dc
    slope = vr / dr - vc / dc
    close_intercept = isclose(intercept, 0., abs_tol=1e-12)
    close_slope = isclose(slope, 0., abs_tol=1e-12)
    if close_intercept and close_slope:
        return {'volume': None, 'status': 'coincident', 'all_positive_volumes': 'tie'}
    volume = -intercept / slope if not close_slope else None
    if volume is not None and volume > 0 and not close_intercept:
        return {'volume': volume, 'status': 'positive_crossover',
                'below': 'C' if intercept > 0 else 'R', 'above': 'C' if slope > 0 else 'R'}
    sign = slope if close_intercept else intercept
    return {'volume': None, 'status': 'one_policy_ahead', 'all_positive_volumes': 'C' if sign > 0 else 'R'}


def threshold(dc, dr, fc, fr, vc, vr, n, a_c):
    if dc <= 0 or dr <= 0:
        return None
    return (dr / dc * (fc + 60 * a_c + n * vc) - (fr + n * vr)) / 60


def resolution(point, ci):
    if point is None or ci['low'] is None:
        return 'unmeasured'
    if point <= 0:
        return 'nonpositive'
    return 'poorly_resolved' if ci['low'] <= 0 <= ci['high'] else 'resolved_positive'


def components(row, arm):
    costs = row['cost'][arm]
    return {**row['outcomes'][arm], **{key: costs[key] for key in CLOCKS}}


def case_mix_table():
    scenarios = []
    for index, (p_text, r_text) in enumerate(product(PREVALENCES, COVERAGES), 1):
        p, r = Fraction(p_text), Fraction(r_text)
        class_weights = {'clean': (1 - p) / 2, 'covered': p * r / 2, 'uncovered': p * (1 - r) / 2}
        weights = {f'{family}/{cls}': str(weight) for family in FAMILIES for cls, weight in class_weights.items()}
        assert len(weights) == 6 and sum(map(Fraction, weights.values())) == 1
        scenarios.append({'id': f'mix-{index:02d}', 'prevalence': p_text, 'coverage': r_text, 'weights': weights})
    return scenarios


def weighted_components(rows, boot, scenario):
    counts = Counter((row['family'], row['class']) for row in rows)
    weights = {tuple(cell.split('/')): float(Fraction(weight)) for cell, weight in scenario['weights'].items()}
    prevalence, coverage = (float(Fraction(scenario[key])) for key in ('prevalence', 'coverage'))
    missing = ['/'.join(cell) for cell, weight in weights.items() if weight and not counts[cell]]
    metadata = {'scenario_id': scenario['id'], 'exact_cell_weights': scenario['weights'],
                'prevalence': prevalence, 'covered_share_of_faults': coverage,
                'family_weights': dict.fromkeys(FAMILIES, .5), 'observed_fixtures': len(boot.ids),
                'observed_reports': len(rows), 'observed_cells': {'/'.join(cell): counts[cell] for cell in weights},
                'missing_positive_weight_cells': missing}
    if missing:
        return {**metadata, 'per_report': None, 'upgrades': None}
    inputs, point = [], Counter()
    for row in rows:
        cell = row['family'], row['class']
        if not weights[cell]:
            continue
        w = weights[cell] / counts[cell]
        vector = {}
        for arm in ARMS:
            vector.update({(arm, f): v * w for f, v in components(row, arm).items()})
        for arm in ('C', 'R'):
            for key in (*CLOCKS, *OUTCOMES):
                vector[arm + '-S', key] = vector[arm, key] - vector['S', key]
        inputs.append((row['family'], row['fixture'], vector, {'mix': w}))
        point.update(vector)
    requests = [((arm, key), 'mix') for arm in ('C-S', 'R-S')
                for key in ('catch', 'wall_s', 'cpu_s', 'calls', 'triage', 'ids', 'abstain', 'false_release', 'false_hold')]
    ci = boot.estimates(inputs, requests)
    return {**metadata, 'false_hold_rate_given_clean': {arm: point[arm, 'false_hold'] / (1 - prevalence) for arm in ARMS},
            'per_report': {arm: {k: point[arm, k] for k in (*CLOCKS, *OUTCOMES)} for arm in ARMS},
            'upgrades': {arm: {'per_report_diff': {k: point[arm + '-S', k] for k in (*CLOCKS, *OUTCOMES)},
                               'intervals': {key: ci[arm + '-S', key] for (a, key), _d in requests if a == arm + '-S'},
                               'yield_resolution': resolution(point[arm + '-S', 'catch'], ci[arm + '-S', 'catch'])}
                         for arm in ('C', 'R')}}


def scenario_grid(mix, fixed):
    upgrades = mix['upgrades']
    component = {arm: u['per_report_diff'] for arm, u in upgrades.items()}
    dc, dr = (component[a]['catch'] for a in ('C', 'R'))
    resolved = all(x['yield_resolution'] == 'resolved_positive' for x in upgrades.values())
    details = {'automated': [], 'conditional_wall': [], 'authoring_thresholds': []}
    for maintenance in (False, True):
        startup = {a: {clock: sum(fixed[a][s][clock] - fixed['S'][s][clock] for s in
                                   (('startup', 'maintenance') if maintenance else ('startup',)))
                       for clock in ('wall_s', 'cpu_s')} for a in ('C', 'R')}
        for clock in ('wall_s', 'cpu_s', 'calls'):
            f = {a: 0. if clock == 'calls' else startup[a][clock] / 60 for a in ('C', 'R')}
            v = {a: component[a][clock] / (1 if clock == 'calls' else 60) for a in ('C', 'R')}
            details['automated'].append({'maintenance': maintenance, 'measure': 'calls' if clock == 'calls' else clock.replace('_s', '_min'),
                'incremental_fixed': f, 'incremental_per_report': v,
                'crossover': crossover(f['C'], f['R'], v['C'], v['R'], dc, dr),
                'poorly_resolved_yield': dc > 0 and dr > 0 and not resolved,
                'effort_per_catch': effort_points(upgrades, f, v)})
        for handling in HANDLING_MIN:
            f = {a: startup[a]['wall_s'] / 60 for a in ('C', 'R')}
            v = {a: component[a]['wall_s'] / 60 + handling * component[a]['ids'] for a in ('C', 'R')}
            for a_c in AUTHOR_HOURS:
                for n in VOLUMES:
                    hours = threshold(dc, dr, f['C'], f['R'], v['C'], v['R'], n, a_c)
                    details['authoring_thresholds'].append({'maintenance': maintenance, 'reports': n,
                        'handling_minutes_per_claim': handling, 'council_authoring_hours': a_c,
                        'replay_authoring_hours_at_tie': hours, 'more_replay_hours_than_council': None if hours is None else hours - a_c,
                        'poorly_resolved_yield': hours is not None and not resolved,
                        'paired_yield_intervals': {arm: upgrades[arm]['intervals']['catch'] for arm in ('C', 'R')}})
                for a_r in AUTHOR_HOURS:
                    k = {'C': f['C'] + 60 * a_c, 'R': f['R'] + 60 * a_r}
                    details['conditional_wall'].append({'maintenance': maintenance, 'handling_minutes_per_claim': handling,
                        'council_authoring_hours': a_c, 'replay_authoring_hours': a_r,
                        'incremental_fixed_minutes': k, 'incremental_minutes_per_report': v,
                        'crossover': crossover(k['C'], k['R'], v['C'], v['R'], dc, dr),
                        'poorly_resolved_yield': dc > 0 and dr > 0 and not resolved,
                        'effort_per_catch': effort_points(upgrades, k, v)})
    return details


def effort_points(upgrades, fixed, variable):
    return {str(n): {arm: (fixed[arm] / n + variable[arm]) / values['per_report_diff']['catch']
                     if values['yield_resolution'] == 'resolved_positive' else None
                     for arm, values in upgrades.items()} for n in VOLUMES}


def setup_measure(out, ledger, packets, predictions, env):
    from evidence import COVERAGE, screen
    from validation import replay_disposition

    if (out / 'setup.json').is_file():
        from bench import read
        return read(out / 'setup.json')
    setup_dir = out / 'operational_setup'
    rows = {'common': {'resources': ['model_system.txt', 'review_prompt.txt', 'evidence.py', 'runtime.py', 'fixtures.py'], 'protocol': 1},
            'S': {'slots': ['S'], 'receipt': None},
            'C': {'slots': ['S', 'Astra', 'Terra'], 'threshold': 2, 'hold_forward': 'union'},
            'R': {'slots': ['R'], 'extraction': COVERAGE, 'worker': 'replay_worker.py', 'failed_replay': 'ABSTAIN'}}
    index = {packet['id']: packet['packet'] for packet in packets}
    by_report = {p['id']: p for p in predictions if p['trial'] == 1}
    measures = {}
    for arm, asset in rows.items():
        units = []
        package = setup_dir / arm
        with ledger.measure('setup', 'build_' + arm, policy=arm):
            asset = {**asset, 'table_field': 'submitted_response_table'}
            if arm != 'common':
                asset['models'] = {slot: SLOTS[slot] for slot in asset['slots']}
                asset['cli_versions'] = {'codex': env['codex']}
            save(package / 'config.json', asset)
            resources = asset.get('resources', []) + ([asset['worker']] if 'worker' in asset else [])
            for name in resources:
                (package / name).write_bytes((ROOT / name).read_bytes())
            total_bytes = sum(p.stat().st_size for p in package.iterdir() if p.is_file())
        units.append(ledger.rows[-1])
        with ledger.measure('setup', 'validate_' + arm, policy=arm):
            verify_setup(arm, asset, index, by_report, screen, replay_disposition)
        units.append(ledger.rows[-1])
        measures[arm] = {'bytes': total_bytes, 'start_events': [r['event'] for r in units],
                         'startup': {clock: sum(r[clock] for r in units) for clock in ('wall_s', 'cpu_s')}}
    for arm in ARMS:
        with ledger.measure('maintenance', 'maintenance_' + arm, policy=arm):
            maintenance_dir = setup_dir / ('drill_' + arm)
            maintenance_dir.mkdir(exist_ok=True)
            revision = deepcopy(index)
            for packet in revision.values():
                packet['submitted_responses'] = packet.pop('submitted_response_table')
            asset = dict(rows[arm], table_field='submitted_responses', protocol=2)
            save(maintenance_dir / 'config.json', asset)
            verify_setup(arm, asset, revision, by_report, screen, replay_disposition)
            (maintenance_dir / 'config.json').unlink()
            maintenance_dir.rmdir()
        row = ledger.rows[-1]
        measures[arm]['maintenance'] = {clock: row[clock] for clock in ('wall_s', 'cpu_s')}
        measures[arm]['maintenance_event'] = row['event']
        measures[arm]['total_setup_bytes_including_common'] = measures['common']['bytes'] + measures[arm]['bytes']
        measures[arm]['total_startup_including_common'] = {clock: measures['common']['startup'][clock] + measures[arm]['startup'][clock]
                                                         for clock in ('wall_s', 'cpu_s')}
    save(out / 'setup.json', measures)
    return measures


def verify_setup(arm, asset, packets, predictions, screen, replay_disposition):
    for artifact, packet in packets.items():
        table = packet[asset['table_field']]
        assert screen(packet['design_brief'], table, packet['report']) == packet['routine_receipt']
        if artifact not in predictions:
            continue
        pred = predictions[artifact]
        votes = pred['votes']
        if arm == 'S':
            assert pred['policies'][arm] == votes['S']
        if arm == 'C':
            assert pred['policies'][arm] == council([votes[s] for s in asset['slots']])
        if arm == 'R':
            claim = asset['extraction']['claim_id']
            assert claim in table and claim == pred['receipt']['claim_id']
            assert pred['policies'][arm] == replay_disposition(votes['R'], pred['replay_failure'])


def scorer_checks(rows=None):
    hold = {'disposition': 'HOLD', 'forwarded': ['X'], 'code': 'valid'}
    assert outcome(hold, {'X': {'truth': 'wrong'}})['catch'] == 0
    assert outcome(hold, {'X': {'truth': 'correct'}})['false_hold'] == 1
    assert outcome(hold, {'X': {'truth': 'consequential'}})['catch'] == 1
    assert outcome(abstain('valid'), {'X': {'truth': 'consequential'}})['catch'] == 0
    assert round(100 * (2 / 3) * zero_event(24), 2) == 7.82
    assert round(100 * (2 / 3) * zero_event(96), 2) == 2.05
    assert round(100 * zero_event(24), 2) == 11.73
    mixes = case_mix_table()
    assert len(mixes) == len({scenario['id'] for scenario in mixes}) == 25
    assert set(next(s['weights'] for s in mixes if (s['prevalence'], s['coverage']) == ('2/3', '1/2')).values()) == {'1/6'}
    assert crossover(0, 60, 2, 1, .1, .1)['volume'] == 60
    assert crossover(0, 0, 1, 1, .1, .1)['status'] == 'coincident'
    assert crossover(0, 0, 1, 1, 0, .1)['status'] == 'nonpositive_yield'
    assert threshold(.1, .2, 30, 40, 3, 2, 25, 1) == 4
    assert resolution(.01, {'low': 0, 'high': .03}) == 'poorly_resolved'
    vector = dict.fromkeys((*CLOCKS, *OUTCOMES), 0.)
    grid_input = {'upgrades': {arm: {'per_report_diff': dict(vector, catch=.1, wall_s=60., cpu_s=15., calls=1.),
                                    'yield_resolution': 'resolved_positive',
                                    'intervals': {'catch': {'low': .01, 'high': .2, 'draws': 10000}}}
                                for arm in ('C', 'R')}}
    grid_fixed = {arm: {'startup': {'wall_s': seconds, 'cpu_s': 0.},
                       'maintenance': {'wall_s': 0., 'cpu_s': 0.}} for arm, seconds in [('S', 0.), ('C', 60.), ('R', 120.)]}
    grid = scenario_grid(grid_input, grid_fixed)
    assert len(grid['conditional_wall']) == 250 and len(grid['authoring_thresholds']) == 150
    assert isclose(grid['authoring_thresholds'][0]['replay_authoring_hours_at_tie'], -1 / 60)
    sample = [dict(unit='call_' + slot, slot=slot, calls=1, cpu_complete=True, wall_s=1, cpu_s=1,
                   tokens={'input_tokens': 10}) for slot in ('S', 'Astra', 'Terra', 'R')]
    assert sum(r['calls'] for r in sample) == 4
    assert policy_cost(sample, 'S')['calls'] == policy_cost(sample, 'R')['calls'] == 1
    assert policy_cost(sample, 'C')['calls'] == 3 and policy_cost(sample, 'C')['tokens']['input_tokens'] == 30
    if rows:
        assert all(row['cost']['C']['calls'] == 3 for row in rows)
        assert all(row['cost']['S']['calls'] == row['cost']['R']['calls'] == 1 for row in rows)
        assert all(row['outcomes'][member] == outcome(row['votes'][member], row['claims'])
                   for row in rows for member in ('S', *ADDED))
    return {'nonconsequential_and_escalation_zero_credit': 'PASS', 'fixture_zero_event_bound': 'PASS',
            'setup_threshold_and_crossover_arithmetic': 'PASS', 'shared_call_and_token_cost': 'PASS',
            'solo_score_reuses_votes': 'PASS' if rows else 'requires_joined_records',
            'exact_mix_weights': 'PASS', 'S3_resolution': 'PASS'}


def total_cost(rows):
    totals, stages, units, tokens = Counter(), defaultdict(Counter), defaultdict(Counter), Counter()
    for row in rows:
        spend = {field: row.get(field, 0) for field in ('wall_s', 'cpu_s', 'calls', 'solves')}
        spend['token_telemetry_calls'] = int(bool(row.get('tokens')))
        totals.update(spend)
        stages[row['stage']].update(spend)
        units[row['unit']].update(spend)
        tokens.update(row.get('tokens', {}))
    return {'overall': dict(totals), 'by_stage': dict(stages), 'by_unit': dict(units), 'tokens': dict(tokens),
            'clock_scope': 'Sequential unit wall time and local CPU for the Python runner plus directly launched CLI and replay processes'}


def repeat_block(rows, enabled):
    if not enabled:
        return {'measured': False}
    first = {r['id']: r for r in rows if r['trial'] == 1}
    repeated = [r for r in rows if r['trial'] == 2]
    for row in repeated:
        assert row['receipt'] == first[row['id']]['receipt']
    return {'measured': True, 'fixtures': len({r['fixture'] for r in repeated}), 'reports': len(repeated),
            'faulty': sum(bool(r['consequential_claims']) for r in repeated),
            'policies': {a: {'disposition_agreement': rate(sum(r['policies'][a]['disposition'] == first[r['id']]['policies'][a]['disposition'] for r in repeated), len(repeated)),
                             'catch_agreement': rate(sum(r['outcomes'][a]['catch'] == first[r['id']]['outcomes'][a]['catch'] for r in repeated), len(repeated))}
                         for a in ARMS}}


def analysis(out, rows, manifest, ledger, setup, seed, frozen_mixes=None):
    primary = [r for r in rows if r['trial'] == 1 and r['schedule'] == 'primary']
    boot = Bootstrap(primary, seed)
    full = manifest['split'] == 'full'
    groups = {'all': stratum(primary, boot, primary=True)}
    for field in ('family', 'class'):
        for key in sorted({r[field] for r in primary}):
            groups[key] = stratum([r for r in primary if r[field] == key], boot)
    for direction in ('false_pass', 'false_fail'):
        groups[direction] = stratum([r for r in primary if direction in r['directions']], boot)
    groups['uncovered_same_observable_different_combination'] = stratum(
        [r for r in primary if r['class'] == 'uncovered' and 'ALT-D' in r['consequential_claims']], boot)
    for family in sorted({r['family'] for r in primary}):
        for report_class in ('clean', 'covered', 'uncovered'):
            name = f'{family}/{report_class}'
            groups[name] = stratum([r for r in primary if r['family'] == family and r['class'] == report_class], boot)
    source = load_rows(out / 'sources.jsonl')
    producer_attempts = [s for s in source if s['normalize_fallback'] is not None]
    mechanisms = mechanism(primary, boot, full)
    cover_ci = groups['covered']['paired']['R minus C']['catch_sensitivity_diff']['interval']
    interaction_ci = mechanisms['coverage_interaction_interval']
    def interpret(ci):
        if not full or ci['low'] is None:
            return 'unmeasured_for_confirmatory_design'
        if ci['low'] > 0:
            return 'positive'
        if ci['low'] != ci['high'] and ci['high'] < 0:
            return 'overturned'
        return 'unresolved'
    mechanisms.update(covered_R_minus_C_interval=cover_ci, covered_interpretation=interpret(cover_ci),
                      interaction_interpretation=interpret(interaction_ci),
                      central_claim_supported=full and max(cover_ci['low'], 0) > 0 and max(interaction_ci['low'], 0) > 0)
    mixes = []
    mix_table = case_mix_table()
    if frozen_mixes is not None and frozen_mixes != mix_table:
        raise ProtocolStop('Case-mix weight table differs from the frozen development table')
    if full:
        for scenario in frozen_mixes if frozen_mixes is not None else mix_table:
            mix = weighted_components(primary, boot, scenario)
            if mix['upgrades'] is not None:
                mix.update(scenario_grid(mix, setup))
            mixes.append(mix)
    repeats = repeat_block(rows, manifest['repeat'])
    unedited_rows = [r for r in rows if r['schedule'] == 'unedited']
    unedited = {'measured': manifest['unedited'], 'screen_eligible': rate(sum(s['screen']['status'] == 'PASS' for s in source), len(source))}
    if manifest['unedited']:
        unedited['outcomes'] = stratum(unedited_rows, Bootstrap(unedited_rows, seed))
    dispositions = Counter((r['trial'], a) for r in rows for a in ARMS if a in r['policies'])
    raw_slot_codes = Counter((r['trial'], role, v['code']) for r in rows for role, v in r['votes'].items())
    cls = Counter((r['family'], r['class']) for r in primary)
    error_types = Counter((r['family'], r['class'], d) for r in primary for d in r['directions'])
    types = Counter(v['reference']['type'] for r in primary for v in r['claims'].values())
    members = ('S', *ADDED)
    best_count = max(groups['all']['policies'][member]['catch']['count'] for member in members)
    best_members = [member for member in members if groups['all']['policies'][member]['catch']['count'] == best_count]
    solo = {'models': {member: SLOTS[member][1] for member in members}, 'best_observed_members': best_members,
            'best_observed_comparison_is_descriptive': True}
    return {'version': 1, 'split': manifest['split'], 'design_mix': {'prevalence': 2 / 3 if full else .5,
                 'covered_fraction_of_faults': .5, 'natural_prevalence_estimated': False},
            'bootstrap': {'seed': seed, 'draws': BOOT_DRAWS, 'unit': 'fixture, resampled within family'},
            'corpus': {'fixtures': len(boot.ids), 'reports': len(primary), 'scheduled_primary_reports': 72 if full else 8,
                       'claims_by_type': dict(types), 'distinct_claim_types': len(types),
                       'screen_eligible': rate(sum(r['screen']['status'] == 'PASS' for r in primary), len(primary)),
                       'clean_and_fault_coverage': {f'{f}/{c}': n for (f, c), n in sorted(cls.items())},
                       'consequential_faults': {f'{f}/{c}/{d}': n for (f, c, d), n in sorted(error_types.items())},
                       'source_proposal_attempts': len(producer_attempts), 'source_valid_json': sum(s['proposal'] is not None for s in source),
                       'producer_fallbacks': rate(sum(s['normalize_fallback'] for s in producer_attempts), len(producer_attempts)),
                       'repairs': sum(len(s['normalize_repairs']) for s in source),
                       'scheduled_trials': manifest['trials'], 'missing_predictions': manifest['trials'] - len(rows),
                       'distinct_artifacts': len({r['id'] for r in rows}),
                       'completed_trials': {f'{trial}/{policy}': n for (trial, policy), n in sorted(dispositions.items())},
                       'slot_codes_by_trial': {f'{trial}/{role}/{code}': n for (trial, role, code), n in sorted(raw_slot_codes.items())},
                       'raw_vote_codes': {role: dict(Counter(r['votes'][role]['code'] for r in primary)) for role in ('S', 'Astra', 'Terra', 'R')}},
            'outcomes': groups, 'solo_council_members': solo, 'council_agreement': agreement(primary), 'replay': replay_table(primary),
            'mechanism': mechanisms, 'setup': setup, 'cost': total_cost(ledger.rows),
            'sensitivity_inputs': {'prevalences': PREVALENCES, 'coverage_shares': COVERAGES, 'case_mix_weights': mix_table,
                                   'handling_minutes_per_claim': HANDLING_MIN,
                                   'council_authoring_hours': AUTHOR_HOURS, 'replay_authoring_hours': AUTHOR_HOURS,
                                   'volumes': VOLUMES, 'primary_upper_benchmark_per_100': BENCHMARK,
                                   'assumptions_descriptive': True, 'human_time_measured': False,
                                   'poorly_resolved_yield': 'Positive point yield and paired 95% interval includes zero'},
            'case_mix_scenarios': mixes, 'repeat': repeats, 'unedited': unedited}


def plot(out, summary):
    from math import log10

    base = next((m for m in summary['case_mix_scenarios'] if (m['prevalence'], m['covered_share_of_faults']) == (2 / 3, .5)), None)
    entry = next((a for a in base.get('automated', []) if a['measure'] == 'wall_min' and not a['maintenance']), None) if base else None
    design = summary['outcomes']['all']['policies']
    chart = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 530" role="img" aria-labelledby="title desc">',
             '<title id="title">Automated review effort</title>',
             '<desc id="desc">Paired efficiency curves for startup alone when positive gains are resolved, otherwise measured minutes per screened report.</desc>',
             '<rect width="820" height="530" fill="white"/><g font-family="Arial,sans-serif" fill="#172626">',
             '<text x="60" y="54" font-size="26" font-weight="bold">Automated review effort</text>']
    colors = {'S': '#5e6770', 'C': '#be5926', 'R': '#197b81'}
    if entry and all(base['upgrades'][arm]['yield_resolution'] == 'resolved_positive' for arm in ('C', 'R')):
        def y_value(arm, n):
            return (entry['incremental_fixed'][arm] / n + entry['incremental_per_report'][arm]) / base['upgrades'][arm]['per_report_diff']['catch']
        cross = entry['crossover']['volume']
        maximum = max(500., (cross or 0.) * 1.1)
        xs = sorted({1., 25., 100., 500., maximum, *(10 ** (k / 96 * log10(maximum)) for k in range(97))})
        values = [y_value(arm, n) for arm in ('C', 'R') for n in xs]
        bottom, top = min(0., min(values)), max(values) or 1.
        def location(n, value):
            return 112 + 615 * log10(n) / log10(maximum), 425 - 315 * (value - bottom) / (top - bottom)
        chart.append('<text x="60" y="80" font-size="15">Startup alone, designed report mix. Minutes per additional consequential catch.</text>')
        chart.append('<path d="M112 110 V425 H727" fill="none" stroke="#687373"/>')
        for value in [bottom + i / 4 * (top - bottom) for i in range(5)]:
            _x, y = location(1, value)
            chart.append(f'<text x="101" y="{y+4:.2f}" text-anchor="end" font-size="12">{value:.2f}</text>')
            chart.append(f'<path d="M112 {y:.2f} H727" stroke="#d9e0e0"/>')
        for n in sorted({1., 25., 100., 500.}):
            x, _y = location(n, bottom)
            chart.append(f'<text x="{x:.2f}" y="446" text-anchor="middle" font-size="12">{n:g}</text>')
        for i, arm in enumerate(('C', 'R')):
            path = ' '.join(f'{x:.2f},{y:.2f}' for x, y in (location(n, y_value(arm, n)) for n in xs))
            chart.append(f'<polyline points="{path}" fill="none" stroke="{colors[arm]}" stroke-width="3"/>')
            chart.append(f'<text x="{250+i*290}" y="500" fill="{colors[arm]}" font-size="15">{"Council" if arm == "C" else "Replay-assisted verifier"}</text>')
        if cross and 1 <= cross <= maximum:
            x, y = location(cross, y_value('C', cross))
            chart.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="6" fill="#172626"/>')
        chart.append('<text x="420" y="475" text-anchor="middle" font-size="14">Screened reports, logarithmic scale</text>')
    else:
        chart.append('<text x="60" y="80" font-size="15">Sequential automated minutes per screened report</text>')
        values = {a: design[a]['effort']['wall_s']['rate'] / 60 for a in ARMS}
        top = max(values.values()) or 1.
        for i, (arm, label) in enumerate(zip(ARMS, ('Single verifier', 'Council', 'Replay-assisted verifier'))):
            y, width = 140 + 96 * i, 455 * values[arm] / top
            chart.append(f'<text x="245" y="{y+21}" text-anchor="end" font-size="15">{escape(label)}</text>')
            chart.append(f'<rect x="265" y="{y}" width="{width:.2f}" height="31" fill="{colors[arm]}"/>')
            chart.append(f'<text x="{272+width:.2f}" y="{y+21}" font-size="13">{values[arm]:.2f}</text>')
        chart.append('<text x="60" y="474" font-size="14">A crossover requires positive incremental catch yields for both upgrades.</text>')
    chart.append('</g></svg>')
    (out / 'break_even.svg').write_text('\n'.join(chart) + '\n', encoding='utf-8')


def result_metrics(summary, group_name):
    selected = summary['outcomes'][group_name]
    r, all_rows = selected['policies']['R'], group_name == 'all'
    pairs = selected['paired']
    main_mix = next((m for m in summary['case_mix_scenarios'] if (m['prevalence'], m['covered_share_of_faults']) == (2 / 3, .5)), None) if all_rows else None
    operational = next((x for x in main_mix.get('automated', []) if x['measure'] == 'wall_min' and not x['maintenance']), None) if main_mix else None
    authoring = next((x for x in main_mix.get('authoring_thresholds', []) if x['reports'] == 100 and not x['maintenance'] and
                      x['council_authoring_hours'] == x['handling_minutes_per_claim'] == 0), None) if main_mix else None
    no_mix = NA + 'no resolved two-upgrade efficiency estimate for this split or mix'
    agreement_rate = summary['council_agreement']['all']['same_correct']['rate'] if all_rows else None
    replay = summary['replay']['discrepancies_forwarded']['rate'] if all_rows else None
    repeat = summary['repeat'].get('policies', {}).get('R', {}).get('disposition_agreement', {}).get('rate') if all_rows else None
    best_member = max(selected['policies'][member]['catch']['count'] for member in summary['solo_council_members']['best_observed_members']) if all_rows else None
    solo_difference = (selected['policies']['C']['catch']['count'] - best_member) if all_rows else None
    values = [selected['denominators']['screened'], r['catch']['rate'], pairs['R minus C']['upper_per_100_screened'],
              r['false_release']['rate'], r['triage']['count'], agreement_rate,
              rate(solo_difference, selected['denominators']['screened'])['rate'] if all_rows else None, replay,
              r['effort']['wall_s']['rate'] / 60 if r['effort']['wall_s']['rate'] is not None else None,
              operational['effort_per_catch']['100']['R'] if operational else no_mix,
              operational['crossover']['volume'] if operational else no_mix,
              authoring['replay_authoring_hours_at_tie'] if authoring else no_mix,
              repeat]
    reasons = {METRICS[5]: 'see overall raw council agreement', METRICS[6]: 'see overall solo council comparison',
               METRICS[7]: 'no in-scope discrepancies or overall figure only', METRICS[-1]: 'repeat block omitted or overall figure only'}
    return {key: value if value is not None else NA + reasons.get(key, 'empty denominator or unresolved estimate')
            for key, value in zip(METRICS, values)}


def publish_export(out, manifest):
    from bench import FROZEN

    names = ('manifest.json', 'reference.jsonl', 'predictions.jsonl', 'sources.jsonl', 'packets.jsonl',
             'collection_ledger.jsonl', 'calls.jsonl', 'results.jsonl', 'break_even.svg')
    with ZipFile(out / 'study_artifacts.zip', 'w', compression=ZIP_DEFLATED, compresslevel=3) as bundle:
        for name in FROZEN:
            bundle.write(ROOT / name, 'harness/' + name)
        for name in names:
            bundle.write(out / name, 'records/' + name)
        if manifest['freeze_path']:
            bundle.write(ROOT / manifest['freeze_path'], 'records/freeze.json')


def score_and_export(out, seed):
    from bench import FROZEN, budgets, checksum, read, versions

    if not (out / 'manifest.json').is_file():
        raise ProtocolStop('Scoring requires the sealed collection manifest')
    manifest = read(out / 'manifest.json')
    for name, expected in manifest['hashes'].items():
        if checksum(out / name) != expected:
            raise ProtocolStop(f'Seal mismatch for {name}')
    collected = out / 'collection_ledger.jsonl'
    if not collected.exists():
        collected.write_bytes((out / 'ledger.jsonl').read_bytes())
    if checksum(collected) != manifest['collection_ledger_sha256']:
        raise ProtocolStop('Sealed collection ledger hash failed')
    if (out / 'scored.json').is_file():
        return
    ledger = Ledger(out / 'ledger.jsonl', manifest['calls'], manifest['approved_budget'])
    if manifest['split'] == 'dev':
        setup = setup_measure(out, ledger, load_rows(out / 'packets.jsonl'), load_rows(out / 'predictions.jsonl'), versions())
    else:
        freeze = read(ROOT / manifest['freeze_path'])
        if checksum(ROOT / manifest['freeze_path']) != manifest['freeze_sha256'] or freeze['sources'] != {name: checksum(ROOT / name) for name in FROZEN}:
            raise ProtocolStop('Scoring code or setup inputs are inconsistent with the freeze')
        setup = freeze['operational_setup']
    report_units = manifest['trials']
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=report_units):
        rows = join(load_rows(out / 'predictions.jsonl'), load_rows(out / 'reference.jsonl'), load_rows(collected))
        temporary = out / 'results.jsonl.tmp'
        temporary.write_text('', encoding='utf-8')
        for row in rows:
            append(temporary, row)
        temporary.replace(out / 'results.jsonl')
        if manifest['split'] == 'dev':
            save(out / 'scorer_validation.json', scorer_checks(rows))
        summary = analysis(out, rows, manifest, ledger, setup, seed)
        save(out / 'summary.json', summary)
        plot(out, summary)
    with ledger.measure('release', 'release_overhead', multiplicity=report_units):
        publish_export(out, manifest)
    summary['cost'] = total_cost(ledger.rows)
    save(out / 'summary.json', summary)
    with ZipFile(out / 'study_artifacts.zip', 'a', compression=ZIP_DEFLATED, compresslevel=3) as bundle:
        for name in ('summary.json', 'ledger.jsonl'):
            bundle.write(out / name, 'records/' + name)
    if manifest['split'] == 'dev':
        caps = budgets(ledger.rows)
        save(out / 'budget.json', caps)
        from bench import DEV, FULL, REPEAT
        freeze_spec = {'version': 1, 'created_at': stamp(), 'sources': {name: checksum(ROOT / name) for name in FROZEN},
                       'environment': versions(), 'models': SLOTS, 'timeouts_s': {'model': MODEL_TIMEOUT, 'replay': REPLAY_TIMEOUT},
                       'seeds': {'dev': DEV, 'full': FULL, 'bootstrap': seed, 'repeat': REPEAT},
                       'operational_setup': setup, 'budgets': caps, 'sensitivity_inputs': summary['sensitivity_inputs']}
        save(out / 'methods.json', freeze_spec)
        first = read(out / 'timings.json')
        costs = {'elapsed_wall_min': first['elapsed_wall_min'] + sum(summary['cost']['by_stage'][stage]['wall_s'] / 60
                         for stage in ('setup', 'maintenance', 'scoring', 'release')),
                 'local_cpu_min': first['local_cpu_min'] + sum(summary['cost']['by_stage'][stage]['cpu_s'] / 60
                         for stage in ('setup', 'maintenance', 'scoring', 'release')),
                 'first_scheduled_observations': first['first_units'], 'budget': caps}
        save(ROOT / 'results' / 'pilot_costs.json', costs)
        save(out / 'timings.json', {**first, **{key: costs[key] for key in ('elapsed_wall_min', 'local_cpu_min')}})
    export_results(summary, manifest['split'])
    save(out / 'scored.json', {'version': 1, 'scored_at': stamp(), 'summary_sha256': checksum(out / 'summary.json')})


def export_results(summary, split):
    filename = 'full.json' if split == 'full' else 'subset.json'
    payload = {'metrics': result_metrics(summary, 'all'),
               'per_dataset': {family: result_metrics(summary, family) for family in ('portal', 'beam')},
               'notes': 'Headline policy summaries use R for accuracy, triage and review wall time. The directional bound is R minus C. '
                        'The resource and efficiency summaries refer to the designed mixture, startup alone and 100 reports where defined. '
                        'The sealed summary contains all arms, denominators, paired contrasts, strata and assumed-time scenarios. Human effort was unmeasured.',
               'comparators': {arm: {'metrics': {key: summary['outcomes']['all']['policies'][arm][metric]['rate']
                       for key, metric in [('sensitivity', 'catch'), ('false_releases', 'false_release'), ('false_flags', 'false_hold')]},
                       'notes': 'One sampled first trial per primary report'} for arm in (*ARMS, *ADDED)},
               'denominators': {'primary_fixtures': summary['corpus']['fixtures'],
                                'primary_and_strata': {name: data['denominators'] for name, data in summary['outcomes'].items()},
                                'repeat': {key: summary['repeat'].get(key) for key in ('fixtures', 'reports', 'faulty')},
                                'unedited_eligibility': summary['unedited']['screen_eligible']}}
    save(ROOT / 'results' / filename, payload)
