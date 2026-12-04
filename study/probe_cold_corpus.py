"""Profile pre-review work on development briefs after the held-out cap stop."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import bench
import evidence
import fixtures
import runtime
from recalibrate_budget import scalar_changes


ROOT = bench.ROOT
DEV = ROOT / 'runs/dev'
OUT = ROOT / 'runs/dev-cold-corpus-probe'
FREEZE = DEV / 'freeze.json'
APPROVAL = ROOT / 'approvals/full.json'
ROUNDS = 72


def probe(index):
    out = OUT / f'process-{index:02d}'
    out.mkdir(exist_ok=False)
    started, cpu_started = time.perf_counter(), time.process_time()
    bench.full_approval(SimpleNamespace(freeze=FREEZE, approval=APPROVAL))
    ledger = runtime.Ledger(out / 'ledger.jsonl', call_limit=0)
    dev_cases = list(fixtures.fixtures(bench.DEV[0], 2))
    dev_responses = {row['id']: row['response'] for row in runtime.load_rows(DEV / 'calls.jsonl')
                     if row['role'] == 'producer'}
    dev_packets = {row['id']: row['packet'] for row in runtime.load_rows(DEV / 'packets.jsonl')}
    # Exercise the held-out collection shape using only copies of the four development briefs.
    families = fixtures.FAMILIES if index % 2 == 0 else fixtures.FAMILIES[::-1]
    cases = [(family, case_index, deepcopy(brief))
             for family in families for case_index in range(12)
             for case_family, dev_index, brief in dev_cases
             if case_family == family and dev_index == case_index % 2]
    responses = {bench.id_for(bench.DEV[0], family, case_index, 'fixture'):
                 dev_responses[bench.id_for(bench.DEV[0], family, case_index % 2, 'fixture')]
                 for family, case_index, _brief in cases}
    limits = {id(brief): dev_packets[bench.id_for(bench.DEV[0], family, case_index % 2, 'clean')]
              ['design_brief']['limits'] for family, case_index, brief in cases}
    set_limits, mutate = evidence.set_limits, evidence.mutate

    def development_limits(brief, prod, rng):
        set_limits(brief, prod, rng)
        brief['limits'] = limits[id(brief)]

    def development_mutation(brief, submitted, family, case_index, variant):
        return mutate(brief, submitted, family, case_index % 2, variant)

    def saved_producer(_ledger, _records, _out, stage, slot, _prompt, _directory, **fields):
        if (stage, slot) != ('corpus', 'producer'):
            raise RuntimeError('This development probe allows saved producer inputs only')
        return responses[fields['id']]

    with tempfile.TemporaryDirectory(prefix='packet-', dir=ROOT / '.isolated') as scratch:
        directory = Path(scratch) / 'packet'
        directory.mkdir()
        with ledger.measure('corpus', 'codex_tool_catalog') as (cost, _):
            cost['child_cpu_s'] = runtime.prepare_codex_catalog(directory.parent)
        with (patch.object(fixtures, 'fixtures', return_value=iter(cases)),
              patch.object(bench, 'call_saved', saved_producer),
              patch.object(evidence, 'set_limits', development_limits),
              patch.object(evidence, 'mutate', development_mutation)):
            bench.build_corpus(out, ledger, directory, {}, bench.DEV[0], True, True)
    runtime.save(out / 'timing.json', {'calls': ledger.attempts, 'first_family': families[0],
                                      'wall_s': time.perf_counter() - started,
                                      'runner_cpu_s': time.process_time() - cpu_started})


def summarize():
    paths = [OUT / f'process-{index:02d}' for index in range(ROUNDS)]
    rows = [row for path in paths for row in runtime.load_rows(path / 'ledger.jsonl')]
    timings = [bench.read(path / 'timing.json') for path in paths]
    if any(t['calls'] for t in timings) or sum(r.get('solves', 0) for r in rows) != ROUNDS * 144:
        raise RuntimeError('Unexpected development probe spend')
    active = bench.read(FREEZE)
    observed = bench.budgets(rows)['plans']['with_both']['units']
    # bench.budgets aliases unedited_gate to fixture for the original eight-report pilot.
    # This probe measures the unedited operation as its own unit.
    unedited = [r for r in rows if r['unit'] == 'unedited_gate']
    observed['unedited_gate'] = {clock: 1.5 * max(
        active['budgets']['cpu_measurement_quantum_s'] if clock == 'cpu_s' else 0.,
        max(r[clock] for r in unedited)) for clock in ('wall_s', 'cpu_s')}
    current_units = active['budgets']['plans']['with_both']['units']
    breaches = Counter((row['unit'], clock) for row in rows for clock in ('wall_s', 'cpu_s')
                       if row[clock] > current_units[row['unit']][clock] * row['multiplicity'])
    candidate = deepcopy(active)
    for plan in candidate['budgets']['plans'].values():
        for unit, caps in observed.items():
            for clock, value in caps.items():
                plan['units'][unit][clock] = max(plan['units'][unit][clock], value)
        for stage in plan['stages'].values():
            for clock in ('wall_s', 'cpu_s'):
                stage[clock] = sum(plan['units'][unit][clock] * n for unit, n in stage['counts'].items())
        plan['total'] = {clock: sum(stage[clock] for stage in plan['stages'].values())
                         for clock in ('wall_s', 'cpu_s')}
    changes = scalar_changes(active, candidate)
    path = OUT / 'candidate-freeze.json'
    runtime.save(path, candidate)
    runtime.save(OUT / 'summary.json', {
        'active_freeze_sha256': bench.checksum(FREEZE), 'candidate_freeze_sha256': bench.checksum(path),
        'candidate_authorized': False, 'cold_development_processes': len(paths), 'model_calls': 0,
        'development_solves': sum(r.get('solves', 0) for r in rows),
        'wall_s': sum(t['wall_s'] for t in timings), 'runner_cpu_s': sum(t['runner_cpu_s'] for t in timings),
        'current_cap_breaches': {f'{unit}/{clock}': n for (unit, clock), n in sorted(breaches.items())},
        'development_candidate_unit_caps': observed, 'cap_only_changes': changes,
        'candidate_plans': {key: value['total'] for key, value in candidate['budgets']['plans'].items()}})


if __name__ == '__main__':
    if len(sys.argv) == 2:
        probe(int(sys.argv[1]))
    else:
        OUT.mkdir(exist_ok=True)
        for index in range(ROUNDS):
            if (OUT / f'process-{index:02d}' / 'timing.json').is_file():
                continue
            subprocess.run([sys.executable, __file__, str(index)], cwd=ROOT, check=True)
        summarize()
