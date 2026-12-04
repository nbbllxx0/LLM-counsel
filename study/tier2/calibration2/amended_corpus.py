"""Calibrated engineering corpus with the amended load and scalar cue gates."""
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from math import hypot, sqrt
import random

import bench
import evidence
import fixtures
import production
import reference_solver
from hard_corpus import assignments, engineering_identity, station_response
from runtime import ProtocolStop

import cue_gate
import mechanics

MECHANISMS = ('propagated_load_factor', 'near_threshold')
COEFFICIENTS = {'beam': [[[-1.088,
            -0.47522268185380456,
            -0.029709957253101216,
            0.618311274408406,
            -1.1355943207110522],
           12.542117901448913],
          [[-1.0, -3.8785922691049817, 8.447462226073895, 0.3462215448342405, -4.759933882548739],
           4.404765958377125],
          [[-1.636389571626971,
            -1.3567434673761491,
            -0.7820028790367952,
            2.8375917330945235,
            -1.7577122532859626],
           7.596872987423078]],
 'portal': [[[-1.088,
              0.007236156045191344,
              -1.0847114444894856,
              0.0024972978358878475,
              0.01538475834528942,
              1.5957358933885777,
              -0.3570728619878185],
             11.166217958201832],
            [[-1.0,
              -5.377813523731346,
              -1.0282249632872227,
              -0.008048586940900528,
              -0.018202716951897915,
              -0.7511309356824425,
              0.7449063605177697],
             11.337365814362837],
            [[-1.6837426111105838,
              -0.5508376242492616,
              -1.740002714653321,
              -0.019808038884105757,
              0.009425950173230266,
              2.2452029116971604,
              -2.7740282777397227],
             12.689572395828275]]}


def high_service(jobs):
    _, direction, _ = jobs[0]
    return (jobs[0][0] == 'covered') == (direction == 'false_pass')


def design(brief, family, jobs, rng):
    amplitude = rng.uniform(.016, .032)
    mechanics.combinations(brief, family, high_service(jobs), COEFFICIENTS[family], amplitude)


def set_limits(brief, table):
    brief['limits'] = {'D': round(sqrt(abs(table['SVC-D'] * table['ALT-D'])), 2)}
    for key in ('M', 'R'):
        criterion = brief['observables'][key][-1]
        largest = max(evidence.demand(table[f'{combo}-{key}'], criterion) for combo in ('SVC', 'ALT'))
        brief['limits'][key] = round(max(.05, 1.25 * largest), 2)


def nearby_options(brief, solved, original, direction):
    _, node, dof, units, _ = brief['observables']['D']
    limit = brief['limits']['D']
    loaded = {tag for name in brief['combinations'] for case in brief['combinations'][name]
              for tag in brief['load_cases'][case]['uniform']}
    locations = []
    for member, (i, j, *_) in brief['members'].items():
        if node not in (i, j) or member in loaded:
            continue
        length = hypot(*(b - a for a, b in zip(brief['nodes_m'][i], brief['nodes_m'][j])))
        for percent in range(1, 36):
            fraction = percent / 100
            station = fraction if node == i else 1 - fraction
            value = station_response(brief, solved, member, station, dof)
            crosses = abs(value) <= limit if direction == 'false_pass' else abs(value) > limit
            if (crosses and value * original > 0 and abs(value / original - 1) <= .10
                    and not evidence.within(round(value, 2), original, units)):
                locations.append((length * fraction, member, station, value))
    return sorted(locations)


def packet(brief, table, factors=None):
    report = evidence.render(brief, table)
    screen = evidence.screen(brief, table, report)
    rendered = evidence.reviewer_packet(brief, table, report, screen)
    if factors is not None:
        rendered['submitted_model']['combinations'] = factors
    return rendered


def fault_options(brief, prod, table, coverage, direction, mechanism):
    combo = 'SVC' if coverage == 'covered' else 'ALT'
    target = combo + '-D'
    mutation = {'target': target, 'mechanism': mechanism, 'direction': direction}
    if mechanism == 'propagated_load_factor':
        multiplier = .94 if direction == 'false_pass' else 1.06
        factors = deepcopy(brief['combinations'])
        factors[combo] = {k: v * multiplier for k, v in factors[combo].items()}
        changed = {key: value * multiplier if key.startswith(combo + '-') else value for key, value in table.items()}
        yield packet(brief, changed, factors), dict(mutation, multiplier=multiplier)
    elif mechanism == 'near_threshold':
        for distance, member, station, value in nearby_options(brief, prod[combo], table[target], direction):
            yield packet(brief, dict(table, **{target: value})), dict(
                mutation, donor_member=member, donor_station_from_i=station, donor_distance_m=distance)
    else:
        raise ProtocolStop('Unrecognized amended fault mechanism')


def check_packet(rendered, span):
    pairs = cue_gate.load_checks(rendered['submitted_model'], span)
    inventory = cue_gate.visible_inventory(rendered)
    visible = cue_gate.scalar_check(inventory, cue_gate.report_targets(rendered))
    return {'submitted_pairs': pairs, 'visible': visible}, inventory


def check_target(inventory, claim, ref):
    # Both visible precisions of the wrong value are checked in check_packet.
    return cue_gate.scalar_check(inventory, [(claim, ref['units'], 'hidden_reference', ref['value'])])


def classify(rendered, ref, mutation, coverage, clean_table):
    if rendered['routine_receipt']['status'] != 'PASS':
        raise evidence.CorpusRejection('Routine screen failed')
    labels = evidence.label(rendered['design_brief'], rendered['report'], ref)
    if not mutation:
        if any(row['truth'] != 'correct' for row in labels.values()):
            raise evidence.CorpusRejection('Clean anchor failed independent verification')
        return labels
    claim = mutation['target']
    wrong = [key for key, value in labels.items() if value['truth'] == 'consequential']
    if wrong != [claim] or labels[claim]['direction'] != mutation['direction']:
        raise evidence.CorpusRejection(f'Wrong fault count, target, or direction: {wrong}')
    mapped = evidence.COVERAGE['claim_id']
    if (claim == mapped) != (coverage == 'covered'):
        raise ProtocolStop('Replay coverage assignment is inconsistent')
    if coverage == 'uncovered' and rendered['submitted_response_table'][mapped] != clean_table[mapped]:
        raise ProtocolStop('Uncovered fault changed the replay scalar')
    if mutation['mechanism'] == 'near_threshold' and not .02 <= labels[claim]['reference_margin'] <= .05:
        raise evidence.CorpusRejection('Near-threshold reference margin outside frozen band')
    return labels


def accepted(rendered, ref, mutation, coverage, clean_table, span):
    labels = classify(rendered, ref, mutation, coverage, clean_table)
    checks, inventory = check_packet(rendered, span)
    if mutation:
        target = mutation['target']
        checks['hidden'] = check_target(inventory, target, labels[target]['reference'])
    valid = (cue_gate.valid_pairs(checks['submitted_pairs']) and not checks['visible']['witnesses']
             and not checks.get('hidden', {}).get('witnesses'))
    return valid, checks, labels


def build(seed, development, mechanisms, excluded, ledger, gate_records):
    per_family = 6 if development else 48
    rng = random.Random(seed ^ 0x4CD559A1)
    arrays = []
    for (family, index, brief), (expected_family, jobs) in zip(fixtures.fixtures(seed, per_family),
                assignments(seed, development, mechanisms), strict=True):
        if family != expected_family:
            raise ProtocolStop('Fixture and assignment order differ')
        owner = bench.id_for(seed, family, index, 'hard-fixture')
        with ledger.measure('corpus', 'design_fixture', id=owner, family=family):
            design(brief, family, jobs, rng)
        prod, ref = {}, {}
        for combo, factors in brief['combinations'].items():
            for name, engine, outputs in (('production', production, prod), ('reference', reference_solver, ref)):
                with ledger.measure('corpus', f'{name}_{family}', id=owner, family=family, combination=combo, solves=1):
                    outputs[combo] = engine.solve(brief, factors)
        arrays.append((family, index, owner, brief, prod, ref, jobs))

    public, private, inputs, identities, failures = [], [], {}, [], []
    for family, index, owner, brief, prod, ref, jobs in arrays:
        fields = {'id': owner, 'family': family}
        with ledger.measure('corpus', 'fixture', **fields):
            table = evidence.read_scalars(brief, prod)
            reference = evidence.read_scalars(brief, ref)
            if any(abs(table[key] - reference[key]) > 1e-8 * max(1., abs(reference[key])) for key in table):
                raise ProtocolStop('Independent solvers disagree before report construction')
            set_limits(brief, table)
            identity = engineering_identity(brief)
            if identity in excluded or identity in identities:
                failures.append(f'{family} {index}: engineering identity overlap')
            identities.append(identity)
            inputs[owner] = (family, brief, prod)
        with ledger.measure('corpus', 'cue_fixture', **fields):
            span = cue_gate.length(brief)
            checks = cue_gate.fixture_checks(brief, ref, span)
        gate_records.append({'fixture': owner, 'family': family, 'length_m': span, 'authoritative_pairs': checks})
        if not cue_gate.valid_pairs(checks):
            failures.append(f'{family} {index}: load pattern or vector residual')

        for coverage, direction, mechanism in [('clean', None, None), *jobs]:
            variant = f'{coverage}:{mechanism}' if mechanism else coverage
            identifier = bench.id_for(seed, family, index, 'hard-' + variant)
            options = fault_options(brief, prod, table, coverage, direction, mechanism) if mechanism else [(packet(brief, table), None)]
            details = {'id': identifier, 'fixture': owner, 'family': family, 'coverage': coverage,
                       'direction': direction, 'mechanism': mechanism, 'options': []}
            picked = None
            kwargs = {'id': identifier, 'family': family}
            with ledger.measure('corpus', 'cue_packet', **kwargs):
                inventory = labels = None
                for rendered, mutation in options:
                    option = {'mutation': mutation}
                    details['options'].append(option)
                    try:
                        labels = classify(rendered, ref, mutation, coverage, table)
                    except evidence.CorpusRejection as error:
                        option['rejection'] = str(error)
                        continue
                    checks, inventory = check_packet(rendered, span)
                    option.update(checks)
                    if cue_gate.valid_pairs(checks['submitted_pairs']) and not checks['visible']['witnesses']:
                        picked = rendered, mutation, labels
                        break
            with ledger.measure('corpus', 'cue_target', **kwargs) if mechanism else nullcontext():
                if picked and mechanism:
                    target = picked[1]['target']
                    details['hidden'] = check_target(inventory, target, labels[target]['reference'])
                    if details['hidden']['witnesses']:
                        # Any alternative extraction aliases the same target, so the hidden-value check is invariant.
                        picked = None
                elif mechanism:
                    details['hidden'] = {'status': 'no_eligible_visible_packet', 'paths_tested': 0}
            gate_records.append(details)
            if picked is None:
                failures.append(f'{family} {index} {variant}/{direction}: no extraction or rendered packet passed its gate')
                continue
            rendered, mutation, labels = picked
            public.append({'id': identifier, 'family': family, 'packet': rendered, 'schedule': 'primary'})
            private.append({'id': identifier, 'class': coverage, 'family': family, 'fixture': owner,
                            'screen': rendered['routine_receipt'], 'claims': labels, 'mutation': mutation,
                            'coverage_map': {**evidence.COVERAGE, 'observable': brief['observables']['D']}})

    expected_count = 2 * per_family * (1 + (len(mechanisms) if development else 2))
    with ledger.measure('corpus', 'corpus_gate', multiplicity=expected_count):
        counts = Counter((r['family'], r['class'], r['mutation']['direction'], r['mutation']['mechanism'])
                         for r in private if r['mutation'])
        expected = {(f, c, d, m): (2 if (fi + ci + di) % 2 == 0 else 1) if development else 24 // len(mechanisms)
                    for fi, f in enumerate(fixtures.FAMILIES) for ci, c in enumerate(('covered', 'uncovered'))
                    for di, d in enumerate(('false_pass', 'false_fail')) for m in mechanisms}
        if counts != expected or len(public) != expected_count:
            failures.append(f'Missing or imbalanced cells; {len(public)}/{expected_count} eligible reports')
    if failures:
        raise evidence.CorpusRejection(' | '.join(failures))
    return public, private, inputs, identities
