"""Frozen engineering construction for the second tier."""
from collections import Counter
from copy import deepcopy
from itertools import product
from math import hypot, sqrt
import random

import bench
import evidence
import fixtures
import production
import reference_solver
from runtime import ProtocolStop, encode

MECHANISMS = ('propagated_load_factor', 'wrong_combination', 'near_threshold')
COVERAGE = ('covered', 'uncovered')
DIRECTIONS = ('false_pass', 'false_fail')
CELLS = tuple(product(fixtures.FAMILIES, COVERAGE, DIRECTIONS))
GEOMETRY_KEYS = ('nodes_m', 'restrained_dofs', 'members', 'load_cases', 'combinations')


def assignments(seed, development, mechanisms):
    rng = random.Random(seed ^ 0x99AE891D)
    for f, family in enumerate(fixtures.FAMILIES):
        if development:
            cells = [(COVERAGE[c], DIRECTIONS[d]) for c, d in product(range(2), repeat=2)
                     for _ in range(2 if (f + c + d) % 2 == 0 else 1)]
            rng.shuffle(cells)
            for coverage, direction in cells:
                yield family, [(coverage, direction, m) for m in mechanisms]
        else:
            directions = list(DIRECTIONS) * 24
            rng.shuffle(directions)
            cell_mechanisms = {}
            for coverage, direction in product(COVERAGE, DIRECTIONS):
                choices = list(mechanisms) * (24 // len(mechanisms))
                rng.shuffle(choices)
                cell_mechanisms[coverage, direction] = iter(choices)
            for covered in directions:
                uncovered = DIRECTIONS[1 - DIRECTIONS.index(covered)]
                yield family, [(coverage, d, next(cell_mechanisms[coverage, d]))
                               for coverage, d in zip(COVERAGE, (covered, uncovered))]


def design_brief(brief, family, jobs, rng):
    if family == 'portal':
        # Keep the extraction instrumentation within a single column across varied frames.
        width = brief['nodes_m'][4][0]
        height = width * (2 / 3) * rng.uniform(.98, 1.02)
        brief['nodes_m'][2][1] = brief['nodes_m'][4][1] = height
        col_i = brief['members'][1][4]
        brief['members'][3][4] = col_i * (5.4 / 1.6) * rng.uniform(.98, 1.02)
        q = brief['load_cases']['G']['uniform'][3][1]
        brief['load_cases']['H']['nodal'][2][0] = round(.155 * q * width, 7)
    else:
        brief['nodes_m'][10][0] = brief['nodes_m'][2][0] * rng.uniform(.29, .31)

    high_service = (jobs[0][0] == 'covered') == (jobs[0][1] == 'false_pass')
    low = {name: rng.uniform(.91, 1.04) for name in brief['load_cases']}
    multiplier = rng.uniform(1.052, 1.059)
    high = {name: factor * multiplier for name, factor in low.items()}
    ultimate = {name: factor * rng.uniform(1.43, 1.50) for name, factor in low.items()}
    svc, alt = (high, low) if high_service else (low, high)
    brief['combinations'] = {'SVC': svc, 'ALT': alt, 'ULT': ultimate}
    return brief


def set_limits(brief, scalars, rng):
    magnitude = abs(scalars['SVC-D'] * scalars['ALT-D'])
    brief['limits'] = {'D': round(sqrt(magnitude) * rng.uniform(.999, 1.001), 2)}
    for key in ('M', 'R'):
        criterion = brief['observables'][key][-1]
        response = max(evidence.demand(scalars[f'{c}-{key}'], criterion) for c in ('SVC', 'ALT'))
        brief['limits'][key] = round(max(.05, response * rng.uniform(1.20, 1.31)), 2)
    if brief['limits']['D'] <= 0:
        raise evidence.CorpusRejection('Nonpositive rounded displacement limit')


def engineering_identity(brief):
    return bench.digest(encode({key: brief[key] for key in GEOMETRY_KEYS}).encode())


def station_response(brief, solved, member, t, dof):
    """Recover displacement from the exact unloaded prismatic element field."""
    first, second, *_ = brief['members'][member]
    a, b = brief['nodes_m'][first], brief['nodes_m'][second]
    x, y = (b[k] - a[k] for k in range(2))
    length = hypot(x, y)
    c, s = x / length, y / length
    u0, v0, r0 = solved['displacement'][first]
    u1, v1, r1 = solved['displacement'][second]
    axial = (1 - t) * (c * u0 + s * v0) + t * (c * u1 + s * v1)
    transverse = ((1 - 3 * t**2 + 2 * t**3) * (-s * u0 + c * v0)
                  + (t - 2 * t**2 + t**3) * length * r0
                  + (3 * t**2 - 2 * t**3) * (-s * u1 + c * v1)
                  + (-t**2 + t**3) * length * r1)
    return 1000 * (c * axial - s * transverse if dof == 1 else s * axial + c * transverse)


def nearby(brief, solved, target_value, direction):
    _, node, dof, units, _ = brief['observables']['D']
    limit = brief['limits']['D']
    loaded = {m for case in brief['load_cases'].values() for m in case['uniform']}
    options = []
    for member, (first, second, *_) in brief['members'].items():
        if node not in (first, second) or member in loaded:
            continue
        distance = hypot(*(b - a for a, b in zip(brief['nodes_m'][first], brief['nodes_m'][second])))
        for percent in range(1, 36):
            fraction = percent / 100
            station = fraction if node == first else 1 - fraction
            value = station_response(brief, solved, member, station, dof)
            crosses = abs(value) <= limit if direction == 'false_pass' else abs(value) > limit
            if (crosses and value * target_value > 0 and abs(value / target_value - 1) <= .10
                    and not evidence.within(round(value, 2), target_value, units)):
                options.append((distance * fraction, member, station, value))
    if not options:
        raise evidence.CorpusRejection(f'No eligible nearby displacement extraction for {direction}')
    distance, member, station, value = min(options)
    return value, {'donor_member': member, 'donor_station_from_i': station, 'donor_distance_m': distance}


def replacement(brief, prod, submitted, coverage, direction, mechanism):
    combo, other = ('SVC', 'ALT') if coverage == 'covered' else ('ALT', 'SVC')
    target = combo + '-D'
    table = dict(submitted)
    model = None
    mutation = {'target': target, 'mechanism': mechanism, 'direction': direction}
    if mechanism == 'propagated_load_factor':
        multiplier = .94 if direction == 'false_pass' else 1.06
        model = deepcopy(brief['combinations'])
        model[combo] = {k: v * multiplier for k, v in model[combo].items()}
        for key in brief['observables']:
            claim = f'{combo}-{key}'
            table[claim] *= multiplier
        mutation['multiplier'] = multiplier
    elif mechanism == 'wrong_combination':
        for key in brief['observables']:
            table[f'{combo}-{key}'] = submitted[f'{other}-{key}']
        mutation['donor_combination'] = other
    elif mechanism == 'near_threshold':
        table[target], donor = nearby(brief, prod[combo], submitted[target], direction)
        mutation.update(donor)
    else:
        raise ProtocolStop('Unrecognized hard fault recipe')
    return table, model, mutation


def build(seed, development, mechanisms, excluded, ledger):
    n = 6 if development else 48
    rng = random.Random(seed ^ 0x4CD559A1)
    specifications = []
    for (f, index, generated), (family, jobs) in zip(fixtures.fixtures(seed, n),
                                                     assignments(seed, development, mechanisms), strict=True):
        if f != family:
            raise ProtocolStop('Fixture order and assignment order disagree')
        brief = design_brief(generated, family, jobs, rng)
        owner = bench.id_for(seed, family, index, 'hard-fixture')
        prod, ref = {}, {}
        for combo, factors in brief['combinations'].items():
            for solver, prefix, store in ((production.solve, 'production', prod),
                                           (reference_solver.solve, 'reference', ref)):
                with ledger.measure('corpus', f'{prefix}_{family}', id=owner, family=family,
                                    combination=combo, solves=1):
                    store[combo] = solver(brief, factors)
        specifications.append((family, index, owner, brief, prod, ref, jobs))
    packets, truth, source_inputs, identities = [], [], {}, []
    failures = []
    for family, index, owner, brief, prod, ref, jobs in specifications:
        with ledger.measure('corpus', 'fixture', id=owner, family=family):
            try:
                make_bundle(seed, family, index, owner, brief, prod, ref, jobs, rng, packets, truth)
            except evidence.CorpusRejection as error:
                failures.append(f'{family} {index}: {error}')
            identity = engineering_identity(brief)
            if identity in excluded or identity in identities:
                failures.append(f'{family} {index}: engineering identity overlap')
            identities.append(identity)
            source_inputs[owner] = (family, brief, prod)
    multiplicity = n * 2 * (4 if development else 3)
    with ledger.measure('corpus', 'corpus_gate', multiplicity=multiplicity):
        if failures:
            raise evidence.CorpusRejection(' | '.join(failures))
        counts = Counter((r['family'], r['class'], r['mutation']['direction'], r['mutation']['mechanism'])
                         for r in truth if r['mutation'])
        expected = {(f, c, d, m): (2 if (fi + ci + di) % 2 == 0 else 1) if development else 24 // len(mechanisms)
                    for fi, f in enumerate(fixtures.FAMILIES) for ci, c in enumerate(COVERAGE)
                    for di, d in enumerate(DIRECTIONS) for m in mechanisms}
        if counts != expected or len(packets) != multiplicity or sum(r['class'] == 'clean' for r in truth) != n * 2:
            raise evidence.CorpusRejection('Allocation, balance or report count mismatch')
    return packets, truth, source_inputs, identities


def make_bundle(seed, family, index, owner, brief, prod, ref, jobs, rng, packets, truth):
    submitted = evidence.read_scalars(brief, prod)
    reference = evidence.read_scalars(brief, ref)
    if any(abs(submitted[key] - reference[key]) > 1e-8 * max(1., abs(reference[key])) for key in submitted):
        raise ProtocolStop('Independent solvers disagree before report construction')
    set_limits(brief, submitted, rng)
    entries = [('clean', submitted, None, None)]
    entries.extend((c, *replacement(brief, prod, submitted, c, d, m)) for c, d, m in jobs)
    for coverage, table, combination_map, mutation in entries:
        report = evidence.render(brief, table)
        screen = evidence.screen(brief, table, report)
        labels = evidence.label(brief, report, ref)
        if screen['status'] != 'PASS':
            raise evidence.CorpusRejection('Rendered report failed the routine screen')
        if mutation is None:
            if any(row['truth'] != 'correct' for row in labels.values()):
                raise evidence.CorpusRejection('Clean anchor failed independent verification')
        else:
            target = mutation['target']
            faults = [key for key, row in labels.items() if row['truth'] == 'consequential']
            claim = labels[target]
            if faults != [target] or claim['direction'] != mutation['direction']:
                raise evidence.CorpusRejection(f'{mutation["mechanism"]} has wrong fault count, target or direction: {faults}')
            mapped = evidence.COVERAGE['claim_id']
            if (target == mapped) != (coverage == 'covered'):
                raise evidence.CorpusRejection('Incorrect mapped-claim assignment')
            if coverage == 'uncovered' and table[mapped] != submitted[mapped]:
                raise evidence.CorpusRejection('Uncovered fault altered the mapped claim')
            if mutation['mechanism'] == 'near_threshold' and not .02 <= claim['reference_margin'] <= .05:
                raise evidence.CorpusRejection('Near-threshold reference margin outside frozen band')
        variant = f'{coverage}:{mutation["mechanism"]}' if mutation else coverage
        identifier = bench.id_for(seed, family, index, 'hard-' + variant)
        packet = evidence.reviewer_packet(brief, table, report, screen)
        if combination_map is not None:
            packet['submitted_model']['combinations'] = combination_map
        packets.append({'id': identifier, 'family': family, 'packet': packet, 'schedule': 'primary'})
        truth.append({'id': identifier, 'class': coverage, 'family': family, 'fixture': owner,
                      'screen': screen, 'claims': labels, 'mutation': mutation,
                      'coverage_map': {**evidence.COVERAGE, 'observable': brief['observables']['D']}})
