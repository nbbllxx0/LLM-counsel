"""Zero-solve development check of the load template design."""
import json
from pathlib import Path
from random import Random
import sys
from time import perf_counter, process_time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent)]
import amended_corpus as corpus
import cue_gate
import evidence
import fixtures
import mechanics


def verify_candidate(family, parameters, amplitude, high_service, validate_near):
    brief = next(value for name, _, value in fixtures.fixtures(20261119, 1) if name == family)
    exact = mechanics.combinations(brief, family, high_service, parameters, amplitude)
    dimension = cue_gate.length(brief)
    table = evidence.read_scalars(brief, exact)
    corpus.set_limits(brief, table)
    if not cue_gate.valid_pairs(cue_gate.fixture_checks(brief, exact, dimension)):
        return False
    anchor = corpus.packet(brief, table)
    if not corpus.accepted(anchor, exact, None, 'clean', table, dimension)[0]:
        return False
    for coverage, direction in zip(('covered', 'uncovered'), ('false_pass', 'false_fail') if high_service
                                   else ('false_fail', 'false_pass')):
        for mechanism in corpus.MECHANISMS if validate_near else corpus.MECHANISMS[:1]:
            options = corpus.fault_options(brief, exact, table, coverage, direction, mechanism)
            try:
                if not any(corpus.accepted(packet, exact, fault, coverage, table, dimension)[0]
                           for packet, fault in options):
                    return False
            except evidence.CorpusRejection:
                return False
    return True


def verify(family, parameters, amplitude, high_service, validate_near=True):
    try:
        return verify_candidate(family, parameters, amplitude, high_service, validate_near)
    except evidence.CorpusRejection:
        return False


def candidate(rng, family):
    uniform = rng.uniform
    displacements = (-1.088, -1., -uniform(1.55, 2.1))
    if family == 'portal':
        slopes = (uniform(-.6, .9), uniform(-7., -4.), uniform(-3, 2))
        shapes = [(x, angle, x + uniform(-.07, .07), uniform(-.025, .025),
                   uniform(-.025, .025), uniform(-3, 3), uniform(-3, 3)) for x, angle in zip(displacements, slopes)]
    else:
        slopes = (uniform(-.1, .1), uniform(4., 9.), uniform(-3, 2))
        shapes = [(x, uniform(-4, 1), angle, uniform(0., 6), uniform(-5, -1))
                  for x, angle in zip(displacements, slopes)]
    return [(shape, uniform(3., 15.)) for shape in shapes]


if __name__ == '__main__':
    wall, cpu = perf_counter(), process_time()
    rng = Random(20261119)
    result, attempts = {}, {}
    for family in ('beam', 'portal'):
        for index in range(1, 7501):
            params = candidate(rng, family)
            if verify(family, params, .024, True, False) and all(
                    verify(family, params, amplitude, service)
                    for amplitude in (.016, .020, .024, .028, .032) for service in (True, False)):
                result[family], attempts[family] = params, index
                print(family, index, params, flush=True)
                break
    payload = {'selected_coefficients': result, 'template_trials_through_selected': attempts, 'calls': 0,
               'solves': 0, 'wall_s': perf_counter() - wall, 'cpu_s': process_time() - cpu}
    (HERE / 'template_probe.json').write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
