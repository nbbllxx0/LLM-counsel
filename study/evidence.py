"""Report rendering, routine checks and independent reference labeling."""
from collections import Counter
from copy import deepcopy
from math import isfinite

from fixtures import COMBINATIONS

UNITS = {'mm': .01, 'kN': .01, 'kN·m': .01, '1': .001}
COVERAGE = {'claim_id': 'SVC-D', 'combination': 'SVC', 'observable_key': 'D'}


class CorpusRejection(ValueError):
    """A completed candidate failed a prespecified corpus gate."""


def numeric(value):
    return type(value) in (int, float) and abs(value) <= 1e12 and isfinite(value)


def demand(value, criterion):
    return max(0., -value) if criterion == 'uplift' else abs(value)


def within(value, expected, unit):
    return abs(value - expected) <= max(UNITS[unit] / 2, abs(expected) * .005)


def read_scalars(brief, tables):
    rows = {}
    for combo in COMBINATIONS:
        for key, (kind, tag, index, _unit, _criterion) in brief['observables'].items():
            raw_index = index if kind == 'end_moment' else index - 1
            factor = 1000. if kind == 'displacement' else .001
            value = tables[combo][kind][tag][raw_index] * factor
            rows[f'{combo}-{key}'] = value
    return rows


def set_limits(brief, production, rng):
    scalars = read_scalars(brief, production)
    brief['limits'] = {}
    for key, (_kind, _tag, _index, _unit, criterion) in brief['observables'].items():
        middle = sum(demand(scalars[f'{c}-{key}'], criterion) for c in ('SVC', 'ALT')) / 2
        brief['limits'][key] = round(middle * rng.uniform(.97, 1.03), 2)
        if brief['limits'][key] <= 0:
            raise ValueError('Project limit must be positive')


def render(brief, submitted):
    claims = {}
    for combo in COMBINATIONS:
        for key, (_kind, _tag, _index, unit, criterion) in brief['observables'].items():
            claim_id = f'{combo}-{key}'
            value = submitted[claim_id]
            utilization = demand(value, criterion) / brief['limits'][key]
            claims[claim_id] = {'type': key, 'combination': combo, 'units': unit,
                                'value': round(value, 2), 'utilization': round(utilization, 3),
                                'action': 'REQUIRED' if utilization > 1 else 'CLEAR'}
    for key in brief['observables']:
        governing = max(COMBINATIONS, key=lambda combo: claims[f'{combo}-{key}']['utilization'])
        claims[f'G-{key}'] = {'type': 'governing', 'observable': key, 'combination': governing}
    return claims


def screen(brief, submitted, report):
    expected_keys = {f'{combo}-{key}' for combo in COMBINATIONS for key in brief['observables']}
    if not isinstance(submitted, dict) or set(submitted) != expected_keys:
        return {'status': 'FAIL', 'reason': 'submitted_schema'}
    if any(not numeric(v) for v in submitted.values()):
        return {'status': 'FAIL', 'reason': 'submitted_number'}
    expected = render(brief, submitted)
    if not isinstance(report, dict) or report.keys() != expected.keys():
        return {'status': 'FAIL', 'reason': 'report_claim_ids'}
    for claim, exp in expected.items():
        row = report[claim]
        if not isinstance(row, dict) or row.keys() != exp.keys():
            return {'status': 'FAIL', 'reason': 'claim_schema', 'claim_id': claim}
        for field, value in exp.items():
            if (numeric(value) and not numeric(row[field])) or row[field] != value:
                return {'status': 'FAIL', 'reason': f'claim_{field}', 'claim_id': claim}
    return {'status': 'PASS', 'checks': ['schema', 'canonical units', 'claim and combination references',
                                         'report-to-table agreement', 'utilization, action and governing arithmetic']}


def normalize(brief, production, proposal):
    submitted = read_scalars(brief, production)
    rendered = render(brief, submitted)
    fallback = not (isinstance(proposal, dict) and isinstance(proposal.get('report'), dict)
                    and isinstance(proposal.get('submitted_response_table'), dict))
    source = {} if fallback else proposal
    repairs = []
    for section, expected in [('submitted_response_table', submitted), ('report', rendered)]:
        proposed = source.get(section, {})
        for claim in sorted(expected.keys() | proposed.keys()):
            if claim not in expected or proposed.get(claim) != expected[claim]:
                repairs.append({'section': section, 'claim_id': claim, 'before': proposed.get(claim),
                                'after': expected.get(claim)})
    return submitted, rendered, repairs, fallback


def mutate(brief, submitted, family, index, variant):
    if variant == 'covered':
        target, donor = 'SVC-D', 'ALT-D'
    elif variant == 'uncovered':
        phase = 2 if family == 'beam' else 0
        key = 'D' if (index + phase) % 4 < 2 else 'M'
        target, donor = f'ALT-{key}', f'SVC-{key}'
    else:
        raise ValueError(f'Unknown variant {variant}')
    table = deepcopy(submitted)
    table[target] = submitted[donor]
    return table, render(brief, table), {'target': target, 'donor': donor}


def label(brief, report, reference_tables):
    from reference_solver import expected_claims

    expected = expected_claims(brief, reference_tables)
    labels = {}
    for claim_id, ref in expected.items():
        actual = report[claim_id]
        if ref['type'] == 'governing':
            correct = actual == ref
            margin = None
            consequential = False
        else:
            response_ok = within(actual['value'], ref['value'], ref['units'])
            utilization_ok = within(actual['utilization'], ref['utilization'], '1')
            discrete_ok = actual['action'] == ref['action']
            correct = response_ok and utilization_ok and discrete_ok
            margin = abs(ref['utilization'] - 1)
            consequential = not response_ok and not discrete_ok and margin >= .02
        direction = ('false_pass' if actual.get('action') == 'CLEAR' else 'false_fail') if consequential else None
        labels[claim_id] = {'truth': 'correct' if correct else ('consequential' if consequential else 'wrong'),
                            'reference': ref, 'reference_margin': margin, 'direction': direction}
    return labels


def gate(rows, per_family, full):
    strata = Counter()
    failures = []
    for row in rows:
        wrong = {key: claim for key, claim in row['claims'].items() if claim['truth'] != 'correct'}
        if row['screen']['status'] != 'PASS':
            failures.append(f'Routine corpus gate failed: {row["id"]}')
        if row['class'] == 'clean':
            if wrong:
                failures.append(f'Clean reference gate failed: {row["id"]} {sorted(wrong)}')
        else:
            faults = [key for key, claim in wrong.items() if claim['truth'] == 'consequential']
            if len(faults) != 1 or faults[0] != row['mutation']['target']:
                failures.append(f'Consequential fault gate failed: {row["id"]} {sorted(wrong)}')
                continue
            expected_coverage = row['class'] == 'covered'
            if (faults[0] == COVERAGE['claim_id']) != expected_coverage:
                failures.append(f'Replay coverage stratum failed: {row["id"]}')
            strata[row['family'], row['class'], wrong[faults[0]]['direction']] += 1
    fixtures = {row['fixture'] for row in rows}
    if len(fixtures) != per_family * 2 or len(rows) != len(fixtures) * (3 if full else 2):
        raise ValueError('Corpus size gate failed')
    from fixtures import FAMILIES
    for family in FAMILIES:
        for coverage in ('covered', 'uncovered'):
            by_direction = [strata[family, coverage, direction] for direction in ('false_pass', 'false_fail')]
            if (full and by_direction != [per_family // 2] * 2) or (not full and sum(by_direction) != 1):
                failures.append(f'Incomplete corpus stratum: {family} {coverage} {by_direction}')
    if failures:
        raise CorpusRejection(' | '.join(failures))


def reviewer_packet(brief, submitted, report, receipt):
    return {'design_brief': brief, 'submitted_model': {key: brief[key] for key in
            ('nodes_m', 'restrained_dofs', 'members', 'load_cases', 'combinations')},
            'submitted_response_table': submitted, 'report': report, 'routine_receipt': receipt}
