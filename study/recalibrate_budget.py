"""Profile the frozen launcher on development data and replace only numeric caps."""

import argparse
from collections import Counter
from copy import deepcopy
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import bench
import evidence
import fixtures
import production
import runtime


ROOT = bench.ROOT
DEV = ROOT / 'runs' / 'dev'
OUT = ROOT / 'runs' / 'dev-budget-recalibration'
SOURCE = OUT / 'original-freeze.json'
ROLES = ('producer', 'S', 'Sol', 'Claude', 'R')
MODEL_ROUNDS = 4
NUMERIC_ROUNDS = 24
SCORING_ROUNDS = 3


class Accounting(ct.Structure):
    _fields_ = [(key, ct.c_longlong) for key in ('user', 'kernel', 'period_user', 'period_kernel')] + [
        (key, wt.DWORD) for key in ('faults', 'total', 'active', 'terminated')]


class ProcessTree:
    def __init__(self):
        api = ct.WinDLL('kernel32', use_last_error=True)
        signatures = (
            ('GetCurrentProcess', (), wt.HANDLE),
            ('CreateJobObjectW', (ct.c_void_p, wt.LPCWSTR), wt.HANDLE),
            ('AssignProcessToJobObject', (wt.HANDLE, wt.HANDLE), wt.BOOL),
            ('QueryInformationJobObject', (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.c_void_p), wt.BOOL),
            ('CloseHandle', (wt.HANDLE,), wt.BOOL),
        )
        for name, args, result in signatures:
            function = getattr(api, name)
            function.argtypes, function.restype = args, result
        self.api = api
        self.job = api.CreateJobObjectW(None, None)
        if not self.job or not api.AssignProcessToJobObject(self.job, api.GetCurrentProcess()):
            raise ct.WinError(ct.get_last_error())
        self.original_invoke = runtime.invoke
        self.observations = []

    def counters(self):
        result = Accounting()
        if not self.api.QueryInformationJobObject(self.job, 1, ct.byref(result), ct.sizeof(result), None):
            raise ct.WinError(ct.get_last_error())
        return result

    def invoke(self, command, data, directory, timeout, env=None):
        before = self.counters()
        parent = time.process_time()
        result = self.original_invoke(command, data, directory, timeout, env)
        parent_cpu = time.process_time() - parent
        after = self.counters()
        direct = result['child_cpu_s']
        tree_cpu = (after.user + after.kernel - before.user - before.kernel) / 1e7
        child_cpu = max(0., tree_cpu - parent_cpu)
        self.observations.append({'program': Path(command[0]).name, 'failure': result['failure'],
                                  'processes_started': after.total - before.total,
                                  'active_processes_after': after.active,
                                  'direct_child_cpu_s': direct, 'tree_cpu_s': tree_cpu,
                                  'parent_cpu_s': parent_cpu, 'descendant_cpu_s': child_cpu})
        result['child_cpu_s'] = max(direct or 0., child_cpu)
        return result

    def close(self):
        self.api.CloseHandle(self.job)


def saved_calls():
    return {(row['id'], row.get('trial', 0), row['role']): row
            for row in runtime.load_rows(DEV / 'calls.jsonl')}


def case_prompt(role, round_index, calls):
    if role == 'producer':
        setup = random.Random(bench.DEV[0] ^ 0xC2B2AE35)
        for position, (family, index, brief) in enumerate(fixtures.fixtures(bench.DEV[0], 2)):
            table = {combo: production.solve(brief, brief['combinations'][combo]) for combo in fixtures.COMBINATIONS}
            evidence.set_limits(brief, table, setup)
            if position == round_index:
                record = calls[bench.id_for(bench.DEV[0], family, index, 'fixture'), 0, role]
                prompt = (ROOT / 'producer_prompt.txt').read_text(encoding='utf-8') + '\n'
                prompt += runtime.encode({'design_brief': brief, 'production_solver_tables_SI': table})
                break
    else:
        packets = runtime.load_rows(DEV / 'packets.jsonl')
        chosen = packets[(0, 3, 4, 7)[round_index]]
        packet = chosen['packet']
        record = calls[chosen['id'], 1, role]
        brief = packet['design_brief']
        for key in ('nodes_m', 'restrained_dofs', 'members'):
            brief[key] = {int(name): value for name, value in brief[key].items()}
        for load in brief['load_cases'].values():
            for key in ('nodal', 'uniform'):
                load[key] = {int(name): value for name, value in load[key].items()}
        packet = evidence.reviewer_packet(brief, packet['submitted_response_table'], packet['report'],
                                           packet['routine_receipt'])
        prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
        if role == 'R':
            prediction = next(r for r in runtime.load_rows(DEV / 'predictions.jsonl') if r['id'] == chosen['id'])
            packet = dict(packet, replay_receipt=prediction['receipt'])
        prompt += runtime.encode(packet)
    if bench.digest(prompt.encode('utf-8')) != record['prompt_sha256']:
        raise runtime.ProtocolStop('Calibration prompt differs from the sealed development prompt')
    return prompt, record


def model_profile(out, round_index, role, ledger, directory):
    prompt, record = case_prompt(role, round_index, saved_calls())
    stage = 'corpus' if role == 'producer' else 'review'
    with (out / 'call-intent.json').open('x', encoding='utf-8') as stream:
        stream.write(runtime.encode({'slot': role, 'planned_calls': 1, 'prompt_sha256': record['prompt_sha256']}))
    response = bench.model_call(ledger, stage, role, prompt, directory,
                                **{key: record[key] for key in ('id', 'family', 'trial') if key in record})
    runtime.save(out / 'call-response.json', response)
    if bench.is_workspace_start_failure(response):
        raise runtime.ProtocolStop(f'Live calibration CLI startup failed in {role}')
    if response['reported_models'] and response['reported_models'] != [runtime.SLOTS[role][1]]:
        raise runtime.ProtocolStop(f'Live calibration model mismatch in {role}')


def numeric_profile(out, round_index, ledger, directory):
    original_fixtures = fixtures.fixtures
    original_solve = production.solve
    if round_index % 2:
        # The production engine first sees a beam in these fresh-process observations.
        family, _index, brief = next(row for row in original_fixtures(bench.DEV[0], 2) if row[0] == 'beam')
        with ledger.measure('corpus', 'production_' + family, family=family, solves=1):
            original_solve(brief, brief['combinations']['SVC'])
        with ledger.measure('corpus', 'reference_' + family, family=family, solves=1):
            bench.reference_solver.solve(brief, brief['combinations']['SVC'])
    calls = saved_calls()
    primary = out / 'primary'
    primary.mkdir()
    packets, _reference = bench.build_corpus(primary, ledger, directory, calls, bench.DEV[0], False, False)
    if runtime.load_rows(primary / 'packets.jsonl') != runtime.load_rows(DEV / 'packets.jsonl'):
        raise runtime.ProtocolStop('Rebuilt development packets differ from the sealed packets')
    bench.review_all(primary, ledger, directory, calls, packets, bench.DEV[1], set())

    triple = out / 'triple'
    triple.mkdir()
    original_gate = evidence.gate
    with patch.object(fixtures, 'fixtures', lambda seed, _n: original_fixtures(seed, 2)), patch.object(
        evidence, 'gate', lambda rows, _n, full: original_gate(rows, 2, full)
    ):
        packets, reference = bench.build_corpus(triple, ledger, directory, calls, bench.DEV[0], True, True)
    source = runtime.load_rows(triple / 'sources.jsonl')
    return packets, reference, source


def score_profile(out, round_index, ledger, directory):
    packets, reference, sources = numeric_profile(out, round_index, ledger, directory)
    # Temporary projections produce no exported benchmark results.
    with tempfile.TemporaryDirectory(prefix='profile-only-', dir=out) as scratch:
        score_projection(Path(scratch), packets, reference, sources, ledger)


def score_projection(projected, packets, reference, sources, ledger):
    original_reference = runtime.load_rows(DEV / 'reference.jsonl')
    original_predictions = {row['id']: row for row in runtime.load_rows(DEV / 'predictions.jsonl')}
    original_costs = runtime.load_rows(DEV / 'collection_ledger.jsonl')
    original_manifest = bench.read(DEV / 'manifest.json')
    candidates = {(row['family'], row['class']): row['id'] for row in original_reference}
    original_source = {row['fixture']: row for row in sources}
    lookup_packets = {row['id']: row for row in packets}
    projected_packets, projected_reference, projected_sources = [], [], []
    predictions, costs, call_records = [], [], []
    calls = saved_calls()
    for index in range(6):
        for row in reference:
            if row['class'] == 'unedited':
                continue
            identifier = f'calibration-copy-{index}-{row["id"]}'
            fixture = f'calibration-copy-{index}-{row["fixture"]}'
            projected_reference.append(dict(row, id=identifier, fixture=fixture))
            projected_packets.append(dict(lookup_packets[row['id']], id=identifier))
            if row['class'] == 'clean':
                projected_sources.append(dict(original_source[row['fixture']], fixture=fixture))
                raw = calls[row['fixture'], 0, 'producer']
                call_records.append(dict(raw, id=fixture))
            pattern = candidates[row['family'], row['class']]
            predictions.append(dict(original_predictions[pattern], id=identifier))
            costs.extend(dict(cost, id=identifier) for cost in original_costs
                         if cost.get('id') == pattern and cost['stage'] == 'review')
            call_records.extend(dict(calls[pattern, 1, role], id=identifier) for role in ROLES[1:])
    count = len(projected_reference)
    assert count == 72 and len(predictions) == 72 and len(call_records) == 312
    with ledger.measure('corpus', 'corpus_gate', multiplicity=count):
        evidence.gate(projected_reference, 12, True)
        for name, rows in [('sources.jsonl', projected_sources), ('packets.jsonl', projected_packets),
                           ('reference.jsonl', projected_reference)]:
            for row in rows:
                runtime.append(projected / name, row)
        for name in bench.COLLECT_FILES:
            (projected / name).touch(exist_ok=True)
    for name, rows in [('predictions.jsonl', predictions), ('collection_ledger.jsonl', costs), ('calls.jsonl', call_records)]:
        for row in rows:
            runtime.append(projected / name, row)
    profile = dict(original_manifest, split='full', trials=count, artifacts=count, calls=len(call_records),
                   scheduled_calls=len(call_records), freeze_path=str(SOURCE.relative_to(ROOT)))
    runtime.save(projected / 'manifest.json', profile)
    subprocess.run([sys.executable, str(Path(__file__).resolve()), 'score-worker', str(projected)],
                   cwd=ROOT, check=True)


def score_worker(projected):
    from scorer import analysis, join, plot, publish_export

    if (projected.parent.parent != OUT or not projected.parent.name.startswith('score-')
            or not projected.name.startswith('profile-only-')):
        raise runtime.ProtocolStop('Scoring profile path is outside the calibration data')
    profile = bench.read(projected / 'manifest.json')
    count = profile['trials']
    ledger = runtime.Ledger(projected.parent / 'ledger.jsonl', call_limit=0)
    setup = bench.read(DEV / 'setup.json')
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=count):
        rows = join(runtime.load_rows(projected / 'predictions.jsonl'), runtime.load_rows(projected / 'reference.jsonl'),
                    runtime.load_rows(projected / 'collection_ledger.jsonl'))
        temporary = projected / 'results.jsonl.tmp'
        temporary.touch()
        for row in rows:
            runtime.append(temporary, row)
        temporary.replace(projected / 'results.jsonl')
        summary = analysis(projected, rows, profile, ledger, setup, bench.BOOTSTRAP)
        runtime.save(projected / 'summary.json', summary)
        plot(projected, summary)
    with ledger.measure('release', 'release_overhead', multiplicity=count):
        publish_export(projected, profile)


def worker(kind, index, role):
    name = f'{kind}-{index:02d}' + (f'-{role}' if role else '')
    out = OUT / name
    out.mkdir(exist_ok=False)
    ledger = runtime.Ledger(out / 'ledger.jsonl', 1 if kind == 'model' else 0)
    tree = ProcessTree()
    started = time.perf_counter()
    try:
        with patch.object(runtime, 'invoke', tree.invoke):
            if bench.versions() != bench.read(SOURCE)['environment']:
                raise runtime.ProtocolStop('Calibration environment differs from the frozen versions')
            with tempfile.TemporaryDirectory(prefix='budget-', dir=ROOT / '.isolated') as scratch:
                directory = Path(scratch) / 'packet'
                directory.mkdir()
                with ledger.measure('corpus', 'codex_tool_catalog') as (cost, _remaining):
                    cost['child_cpu_s'] = runtime.prepare_codex_catalog(directory.parent)
                if kind == 'model':
                    model_profile(out, index, role, ledger, directory)
                elif kind == 'numeric':
                    numeric_profile(out, index, ledger, directory)
                else:
                    score_profile(out, index, ledger, directory)
        if any(row['active_processes_after'] != 1 for row in tree.observations):
            raise runtime.ProtocolStop('A child outlived a calibration invocation')
        completed = True
    finally:
        counters = tree.counters()
        runtime.save(out / 'processes.json', tree.observations)
        runtime.save(out / 'timings.json', {
            'complete': locals().get('completed', False), 'wall_s': time.perf_counter() - started,
            'local_tree_cpu_s': (counters.user + counters.kernel) / 1e7, 'calls': ledger.attempts})
        tree.close()


def prepare():
    OUT.mkdir(exist_ok=True)
    original = SOURCE if SOURCE.is_file() else DEV / 'freeze.json'
    freeze = bench.read(original)
    manifest = bench.read(DEV / 'manifest.json')
    if freeze['sources'] != {name: bench.checksum(ROOT / name) for name in bench.FROZEN}:
        raise runtime.ProtocolStop('Frozen sources differ')
    if (manifest['split'] != 'dev' or manifest['trials'] != 8 or
            any(bench.checksum(DEV / name) != sha for name, sha in manifest['hashes'].items()) or
            bench.checksum(DEV / 'collection_ledger.jsonl') != manifest['collection_ledger_sha256']):
        raise runtime.ProtocolStop('Development inputs are not the sealed eight-report collection')
    if not SOURCE.exists():
        SOURCE.write_bytes(original.read_bytes())
    original_budget = OUT / 'original-budget.json'
    if not original_budget.exists():
        if bench.read(DEV / 'budget.json') != freeze['budgets']:
            raise runtime.ProtocolStop('Original development budget differs from the original freeze')
        original_budget.write_bytes((DEV / 'budget.json').read_bytes())


def launch(modes, limit):
    prepare()
    slots = [('model', index, role) for index in range(MODEL_ROUNDS) for role in ROLES]
    numeric = [('numeric', index, '') for index in range(NUMERIC_ROUNDS)]
    scoring = [('score', index, '') for index in range(SCORING_ROUNDS)]
    tasks = [task for task in (*slots, *numeric, *scoring) if task[0] in modes]
    for kind, index, role in tasks[:limit]:
        name = f'{kind}-{index:02d}' + (f'-{role}' if role else '')
        work = OUT / name
        if work.is_dir():
            if not (work / 'timings.json').is_file() or not bench.read(work / 'timings.json')['complete']:
                raise runtime.ProtocolStop(f'Incomplete calibration unit preserved at {work}')
            continue
        subprocess.run([sys.executable, str(Path(__file__).resolve()), 'worker', kind, str(index), role],
                       cwd=ROOT, check=True)
        print(f'Completed development calibration {name}', flush=True)


def scalar_changes(original, replacement, path=()):
    if isinstance(original, dict):
        if original.keys() != replacement.keys():
            raise runtime.ProtocolStop(f'Freeze schema changed at {path}')
        return [change for key in original for change in
                scalar_changes(original[key], replacement[key], (*path, key))]
    if original == replacement:
        return []
    if (path[0] != 'budgets' or path[-1] not in ('wall_s', 'cpu_s') or not isinstance(original, (int, float)) or
            not isinstance(replacement, (int, float)) or original > replacement):
        raise runtime.ProtocolStop(f'Non-cap freeze change at {path}')
    return [{'path': '.'.join(path), 'original': original, 'replacement': replacement}]


def seal():
    prepare()
    original = bench.read(SOURCE)
    runs = [*sorted(OUT.glob('model-*')), *sorted(OUT.glob('numeric-*')), *sorted(OUT.glob('score-*'))]
    timings = [bench.read(work / 'timings.json') for work in runs]
    if (Counter(work.name.split('-')[0] for work in runs) !=
            {'model': MODEL_ROUNDS * len(ROLES), 'numeric': NUMERIC_ROUNDS, 'score': SCORING_ROUNDS} or
            any(not row['complete'] for row in timings)):
        raise runtime.ProtocolStop('The calibration schedule is incomplete')
    new_rows = [row for work in runs for row in runtime.load_rows(work / 'ledger.jsonl')]
    calls = [row for row in new_rows if row['calls']]
    if Counter(row['slot'] for row in calls) != dict.fromkeys(ROLES, MODEL_ROUNDS):
        raise runtime.ProtocolStop('Calibration call accounting differs from its fixed schedule')
    saved = runtime.load_rows(DEV / 'ledger.jsonl')
    sessions = [(runtime.SLOTS[row['slot']][0], row['session'])
                for row in saved + calls if row.get('session')]
    if len(sessions) != len(set(sessions)):
        raise runtime.ProtocolStop('A calibration session was reused')
    # The original first-use Astra verification supplies a comparable CPU observation for each
    # Codex role. The workload-specific wall measurements still come from the actual role.
    first_codex = next(row for row in saved if row['unit'] == 'verify_S')
    startup = [dict(first_codex, unit='call_' + role, wall_s=0., calls=0)
               for role in ROLES if runtime.SLOTS[role][0] == 'codex']
    proposed = bench.budgets(saved + new_rows + startup)
    replacement = deepcopy(original)
    for name, plan in replacement['budgets']['plans'].items():
        for unit, cap in plan['units'].items():
            for clock in cap:
                cap[clock] = max(cap[clock], proposed['plans'][name]['units'][unit][clock])
        for stage in plan['stages'].values():
            for clock in ('wall_s', 'cpu_s'):
                stage[clock] = sum(plan['units'][unit][clock] * count for unit, count in stage['counts'].items())
        plan['total'] = {clock: sum(stage[clock] for stage in plan['stages'].values()) for clock in ('wall_s', 'cpu_s')}
    changes = scalar_changes(original, replacement)
    if not changes:
        raise runtime.ProtocolStop('No numeric cap was recalibrated')
    new_freeze = OUT / 'freeze.json'
    runtime.save(new_freeze, replacement)
    runtime.save(OUT / 'budget.json', replacement['budgets'])
    ledger = OUT / 'ledger.jsonl'
    with ledger.open('w', encoding='utf-8', newline='\n') as stream:
        for work in runs:
            for row in runtime.load_rows(work / 'ledger.jsonl'):
                stream.write(runtime.encode(dict(row, calibration_run=work.name)) + '\n')
    runtime.save(OUT / 'cap-diff.json', {'original_sha256': bench.checksum(SOURCE), 'replacement_sha256': bench.checksum(new_freeze),
                                        'calibrator_sha256': bench.checksum(Path(__file__)), 'ledger_sha256': bench.checksum(ledger),
                                        'only_numeric_caps_changed': True, 'changes': changes})
    runtime.save(OUT / 'timings.json', {'development_calls': sum(row['calls'] for row in timings),
                                        'sequential_wall_min': sum(row['wall_s'] for row in timings) / 60,
                                        'local_tree_cpu_min': sum(row['local_tree_cpu_s'] for row in timings) / 60})
    # Keep the canonical command unchanged. Replace its freeze only after writing the audit record.
    if bench.checksum(DEV / 'freeze.json') not in (bench.checksum(SOURCE), bench.checksum(new_freeze)):
        raise runtime.ProtocolStop('Unexpected content at the canonical development freeze')
    temporary = DEV / 'freeze.json.recalibrated'
    temporary.write_bytes(new_freeze.read_bytes())
    temporary.replace(DEV / 'freeze.json')
    runtime.save(DEV / 'budget.json', replacement['budgets'])


def file_request():
    proof = bench.read(OUT / 'cap-diff.json')
    freeze = DEV / 'freeze.json'
    if bench.checksum(freeze) != proof['replacement_sha256'] or not proof['only_numeric_caps_changed']:
        raise runtime.ProtocolStop('Recalibrated freeze has not been verified')
    plans = bench.read(freeze)['budgets']['plans']
    timings = bench.read(OUT / 'timings.json')
    mandatory = plans['mandatory']

    def describe(name):
        plan = plans[name]
        stages = ', '.join(f"{stage} {cap['wall_s'] / 60:.3f}/{cap['cpu_s'] / 60:.3f}"
                           for stage, cap in plan['stages'].items())
        total = plan['total']
        return (f"{plan['calls']} calls, {plan['solves']} solves, "
                f"{total['wall_s'] / 60:.3f} wall minutes, {total['cpu_s'] / 60:.3f} local CPU minutes "
                f"(stage caps in wall/CPU minutes are {stages}).")

    plan = (
        "Approve one fresh mandatory held-out collection of 24 fixtures and 72 reports. "
        "The frozen schedule is 24 producers and 288 reviewer slots, 72 production solves, "
        "72 independent reference solves and 72 partial replays. "
        "The budget-only replacement was derived on the sealed development inputs with "
        f"{timings['development_calls']} additional calls and the unchanged 1.5 multiplier on "
        "maximum observations. The fixtures, seeds, prompts, CLI settings, voting, scoring and "
        "analysis are unchanged. Astra and Sol use gpt-6.2-astra and gpt-6.2-sol with Codex CLI 0.170.0. "
        "Claude uses claude-opus-5-5 with Claude Code 2.1.312. Each role uses low reasoning and a fresh tool-free session. "
        f"The mandatory plan caps are {describe('mandatory')} "
        "The receipt-only control adds zero calls and zero solves. "
        f"Both optional blocks are excluded from the requested authorization. With repeats the plan would use {describe('with_repeat')} "
        f"With unedited proposals it would use up to {describe('with_unedited')} "
        f"With both it would use up to {describe('with_both')} "
        "The earlier stopped producer timeout was one separate attempted held-out call. "
        "Neither stopped launch made a reviewer call or yielded a held-out study outcome. "
        "The fresh collection will regenerate all proposals. "
        f"Bind approval to freeze SHA-256 {proof['replacement_sha256']} in approvals/full.json "
        f"with approved=true, calls={mandatory['calls']}, repeat=false, unedited=false, "
        f"wall_s={mandatory['total']['wall_s']!r} and cpu_s={mandatory['total']['cpu_s']!r}. "
        "The entire fresh held-out collection waits for the renewed authorization."
    )
    record = {'purpose': 'Collect the frozen held-out structural report comparison and measure automated effort '
                         'for the single verifier, council and replay-assisted verifier under recalibrated caps.',
              'estimated_calls': mandatory['calls'], 'plan': plan}
    request = ROOT / 'llm_call_request.json'
    if request.exists() and bench.read(request) != record:
        raise runtime.ProtocolStop('A different call request is already pending')
    runtime.save(request, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    collect = commands.add_parser('collect')
    collect.add_argument('modes', nargs='+', choices=('model', 'numeric', 'score'))
    collect.add_argument('--limit', type=int, default=None)
    child = commands.add_parser('worker')
    child.add_argument('kind', choices=('model', 'numeric', 'score'))
    child.add_argument('index', type=int)
    child.add_argument('role', choices=('', *ROLES))
    score = commands.add_parser('score-worker')
    score.add_argument('input', type=Path)
    commands.add_parser('seal')
    commands.add_parser('request')
    args = parser.parse_args()
    if args.action == 'worker':
        if ((args.kind == 'model') != bool(args.role) or
                not 0 <= args.index < {'model': MODEL_ROUNDS, 'numeric': NUMERIC_ROUNDS, 'score': SCORING_ROUNDS}[args.kind]):
            parser.error('Calibration unit is outside the fixed schedule')
        worker(args.kind, args.index, args.role)
    elif args.action == 'collect':
        launch(args.modes, args.limit)
    elif args.action == 'score-worker':
        score_worker(args.input.resolve())
    elif args.action == 'seal':
        seal()
    else:
        file_request()


if __name__ == '__main__':
    main()
