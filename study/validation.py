"""Published numerical anchors and development instrument checks."""
from copy import deepcopy
from itertools import product
from math import isclose

from evidence import gate, render, screen
from fixtures import beam, portal
from production import solve as production
from reference_solver import solve as reference
from runtime import abstain, council, parse_vote


def equal(a, b):
    if not isclose(a, b, rel_tol=1e-8, abs_tol=1e-7):
        raise ValueError(f'Numerical anchor mismatch: {a} versus {b}')


def anchors():
    public_beam = beam()
    force = -public_beam['load_cases']['P']['nodal'][10][1]
    length = public_beam['nodes_m'][2][0]
    for solve in (production, reference):
        tables = solve(public_beam, {'P': 1.})
        for node, ratio in [(1, 13), (2, 22), (3, -3)]:
            equal(tables['reaction'][node][1], ratio * force / 32)
        equal(tables['end_moment'][2][1], -3 * force * length / 32)
        public_portal = portal()
        tables = solve(public_portal, {'H': 1., 'G': 1.})
        equal(sum(reaction[0] for reaction in tables['reaction'].values()), -2000.)
        equal(sum(reaction[1] for reaction in tables['reaction'].values()), 60000.)
        equal(tables['reaction'][1][2] + tables['reaction'][3][1] * 6., 188000.)
        equal(tables['displacement'][2][0], .007535708535741)
    cantilever = {'nodes_m': {1: [0., 0.], 2: [3., 0.]}, 'restrained_dofs': {1: [1, 1, 1]},
                  'members': {1: [1, 2, 200e9, .012, .0008]},
                  'load_cases': {'P': {'nodal': {2: [0., -1000., 0.]}, 'uniform': {}}}}
    for solve in (production, reference):
        tables = solve(cantilever, {'P': 1.})
        equal(tables['displacement'][2][1], -1000 * 3**3 / (3 * 200e9 * .0008))
        equal(tables['reaction'][1][1], 1000.)
        equal(tables['end_moment'][1][0], 3000.)
    return {'published_beam_closed_form': 'PASS', 'published_portal_and_equilibrium': 'PASS',
            'analytical_cantilever': 'PASS', 'validation_solves': 6}


def replay_disposition(vote, failure):
    return abstain('replay_' + failure) if failure else vote


def instrument_checks(first_packet, rows):
    ids = first_packet['report']
    bad = parse_vote({'text': '{"decision":"HOLD","claim_id":"x","reason":"bad"}', 'failure': None}, ids)
    assert bad == abstain('invalid_claim_id')
    assert parse_vote({'text': '{"decision":[]}', 'failure': None}, ids)['code'] == 'malformed_schema'
    hold = parse_vote({'text': '{"decision":"HOLD","claim_id":"SVC-D","reason":"test"}', 'failure': None}, ids)
    other = dict(hold, forwarded=['ALT-D'])
    release = dict(abstain('valid'), disposition='RELEASE')
    none = abstain('valid')
    for votes in product((release, hold, other, none), repeat=3):
        disposition = [v['disposition'] for v in votes]
        actual = council(votes)
        expected = next((d for d in ('RELEASE', 'HOLD') if disposition.count(d) >= 2), 'ABSTAIN')
        assert actual['disposition'] == expected
        assert set(actual['forwarded']) == ({key for vote in votes for key in vote['forwarded']}
                                             if expected == 'HOLD' else set())
    assert replay_disposition(hold, 'timeout') == abstain('replay_timeout')
    broken = deepcopy(first_packet)
    broken['report']['SVC-D']['units'] = 'm'
    assert screen(broken['design_brief'], broken['submitted_response_table'], broken['report'])['status'] == 'FAIL'
    brief = deepcopy(first_packet['design_brief'])
    brief['limits']['D'] = 1.
    submitted = dict(first_packet['submitted_response_table'], **{'SVC-D': 1.0049})
    report = render(brief, submitted)
    assert report['SVC-D']['value'] == 1. and report['SVC-D']['utilization'] == 1.005
    assert report['SVC-D']['action'] == 'REQUIRED' and screen(brief, submitted, report)['status'] == 'PASS'
    for field, value in [('value', 1.0049), ('utilization', 1.), ('action', 'CLEAR')]:
        wrong = dict(report, **{'SVC-D': dict(report['SVC-D'], **{field: value})})
        assert screen(brief, submitted, wrong)['reason'] == f'claim_{field}'
    assert set(first_packet) == {'design_brief', 'submitted_model', 'submitted_response_table', 'report', 'routine_receipt'}
    gate(rows, 2, False)
    return {'routine_check': 'PASS', 'vote_patterns': 64, 'invalid_ids': 'PASS', 'replay_failure': 'PASS',
            'review_packet_fields': 'PASS', 'independent_labels': 'PASS', 'submitted_precision': 'PASS'}
