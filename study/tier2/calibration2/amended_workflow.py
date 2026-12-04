"""Tier 2 timings, budgeted collection, and approval boundary."""
from pathlib import Path
import random
import sys
import tempfile

import baseline_workflow as baseline
from baseline_recovery import live_prompt_packet
import bench
import evidence
from calibration import (DEV, FULL, HERE, METHODS, SCHEDULED, candidate_schedule,
                         check_environment, local_path, prior_evidence, sources)
from hard_workflow import audit, collect, profile_paths, source_records, validate_shared_setup
from amended_corpus import build, engineering_identity
import scorer
from runtime import (ROOT, SLOTS, BudgetStop, Ledger, PlanLedger, ProtocolStop, append, encode, invoke,
                     load_rows, parse_vote, replay, save, stamp)

CLOCKS = baseline.CLOCKS
WORKFLOW_SOURCES = ('amended_workflow.py', 'amended_reporting.py', '../hard_workflow.py', '../hard_reporting.py')
POST = {'assembly': {'assemble_block': 288}, 'scoring': {'scoring_overhead': 288},
        'release': {'release_overhead': 288}}
TierLedger = PlanLedger


def schedule(kind):
    gate = candidate_schedule(96, False)['corpus']
    if kind == 'seed':
        return {'corpus': gate}
    corpus = {'producer_overhead': 96, 'call_producer': 96, 'producer_finalize': 96}
    if kind == 'live':
        corpus.update(gate, environment=1, codex_tool_catalog=1)
    return {'corpus': corpus, 'review': {unit: (144 if unit.startswith('replay_') else 288)
                                        for unit in bench.expected_plan(True)['review']},
            'sealing': {'seal_block': 288}, **POST}


def time_roles(dev, frozen, selection):
    out = dev / 'timing'
    if (out / 'manifest.json').exists():
        baseline.verify_files(out, bench.read(out / 'manifest.json')['hashes'])
        return
    if out.exists():
        resume_timing_profile(dev, out, frozen)
        return
    out.mkdir()
    ledger = Ledger(out / 'ledger.jsonl', 4, scope='timing')
    packets = {row['id']: dict(row, packet=live_prompt_packet(row['packet'])) for row in load_rows(dev / 'packets.jsonl')}
    scheduled = [packets[key] for key in bench.read(dev / 'gate.json')['calibration_call_order']]
    # Calibration and the timing rule use independently initialized streams with the pinned seed.
    timing_packets = [p for p in packets.values() if p['id'] in set(p['id'] for p in scheduled)]
    rng = random.Random(DEV[1])
    rng.shuffle(timing_packets)
    chosen = {}
    for item in timing_packets:
        chosen.setdefault(item['family'], item)
    raw_inputs = bench.read(dev / 'timing_inputs.json')
    identifiers = [row['fixture'] for row in load_rows(dev / 'sources.jsonl')]
    random.Random(DEV[1]).shuffle(identifiers)
    owner = identifiers[0]
    family, brief, production = raw_inputs[owner]
    brief = live_prompt_packet({'design_brief': brief, 'submitted_model': brief})['design_brief']
    production = {combo: {kind: {int(tag): value for tag, value in values.items()} for kind, values in result.items()}
                  for combo, result in production.items()}
    base_prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8')
    details = {'producer': owner, 'S': scheduled[0]['id'],
               'Astra': timing_packets[0]['id'], 'Terra': timing_packets[1]['id'],
               'R': timing_packets[0]['id'], 'replay': {f: p['id'] for f, p in chosen.items()}}
    save(out / 'timing_packets.json', details)
    with tempfile.TemporaryDirectory(prefix='tier2-timing-', dir=out) as temp:
        scratch = Path(temp) / 'empty'
        scratch.mkdir()
        check_environment(ledger, scratch.parent, frozen)
        source_records(out, ledger, {owner: (family, brief, production)}, scratch, stub=False)
        receipts = {}
        for f, item in chosen.items():
            packet = item['packet']
            keys = {'id': item['id'], 'family': f, 'trial': 1}
            receipts[item['id']] = replay(ledger, 'review', packet['design_brief'],
                                          packet['submitted_response_table'][evidence.COVERAGE['claim_id']], scratch, **keys)
        if any(failure for _, failure in receipts.values()):
            raise ProtocolStop('A scheduled development replay failed')
        parsed = {}
        for role in ('Astra', 'Terra', 'R'):
            item = packets[details[role]]
            keys = {'id': item['id'], 'family': item['family'], 'trial': 1}
            packet = item['packet']
            if role == 'R':
                with ledger.measure('review', 'packet_R', charge=['R'], **keys):
                    prompt = base_prompt + '\n' + encode(dict(packet, replay_receipt=receipts[item['id']][0]))
            else:
                with ledger.measure('review', 'packet_overhead', **keys):
                    prompt = base_prompt + '\n' + encode(packet)
            result = bench.dispatch(ledger, {}, out, 'review', role, prompt, scratch, **keys)
            with ledger.measure('review', 'timing_parse', role=role, **keys):
                parsed[role] = parse_vote(result, packet['report'])
        if any(r['response']['failure'] for r in load_rows(out / 'calls.jsonl')):
            raise ProtocolStop('A timing CLI failed to return a fresh result')
    save(out / 'timing_votes.json', parsed)
    sessions = [(SLOTS[r['role']][0], r['response']['session'])
                for source in (dev, out) for r in load_rows(source / 'calls.jsonl')]
    if len(sessions) != SCHEDULED + 4 or len(set(sessions)) != SCHEDULED + 4 or not all(s for _, s in sessions):
        raise ProtocolStop('Timing and calibration sessions are not distinct')
    validate_shared_setup(dev, frozen, ledger)
    finish_timing(dev, out, frozen, receipts)


def resume_timing_profile(dev, out, frozen):
    """Repeat only the local projected workload after a profiling error."""
    rows = load_rows(out / 'ledger.jsonl')
    calls = load_rows(out / 'calls.jsonl')
    roles = {r['role'] for r in calls}
    sessions = [r['response']['session'] for source in (dev, out) for r in load_rows(source / 'calls.jsonl')]
    if (len(calls) != 4 or roles != {'producer', 'Astra', 'Terra', 'R'}
            or len(sessions) != SCHEDULED + 4 or len(set(sessions)) != SCHEDULED + 4 or not all(sessions)
            or any(call['response']['failure'] for call in calls)
            or sum(r.get('solves', 0) for r in rows) != 2 or sum(r['calls'] for r in rows) != 4
            or sum(r['stage'] == 'setup_validation' and r['completed'] for r in rows) != 4
            or not (out / 'timing_votes.json').exists()):
        raise ProtocolStop('The saved timing path did not complete all authorized calls, replays and validation')
    saved = {r['family']: (r['receipt'], r['replay_failure']) for r in load_rows(ROOT / 'runs/dev/predictions.jsonl')}
    receipt_ids = bench.read(out / 'timing_packets.json')['replay']
    receipts = {identifier: saved[family] for family, identifier in receipt_ids.items()}
    save(out / 'profiling_recovery.json', {
        'reason': 'The original projected workload exceeded the summary byte limit before persisting its local ledger.',
        'projected_receipt_source': 'Sealed Tier 1 development schema placeholders',
        'timing_calls_reused': 4, 'timing_solves_reused': 2, 'additional_calls': 0, 'additional_solves': 0})
    finish_timing(dev, out, frozen, receipts)


def finish_timing(dev, out, frozen, receipts):
    from amended_reporting import score_payload, package

    profile_paths(dev, out, receipts, frozen['operational_setup'], score_payload, package)
    measured = timing_measurements(dev, out)
    save(out / 'budget.json', measured)
    save(out / 'manifest.json', {'version': 1, 'tier': 2, 'calibration_selection_sha256': bench.checksum(dev / 'selection.json'),
                                 'hashes': baseline.files_hashes(out, ('ledger.jsonl', 'calls.jsonl', 'timing_packets.json',
                                                                       'timing_votes.json', 'budget.json', 'profile_ledger.jsonl')),
                                 'sealed_at': stamp()})


def timing_measurements(dev, out):
    calibration = load_rows(dev / 'ledger.jsonl')
    timing = load_rows(out / 'ledger.jsonl')
    profiles = load_rows(out / 'profile_ledger.jsonl')
    local = baseline.observed_units(calibration + timing + profiles, stub=True)
    live = baseline.observed_units(calibration + timing + profiles, stub=False)
    first = next(row for row in calibration if row['unit'] == 'call_S')
    live['call_S'] = {clock: first[clock] for clock in CLOCKS}
    for family in ('portal', 'beam'):
        for kind in ('production', 'reference', 'replay'):
            unit = f'{kind}_{family}'
            first = next(r for r in calibration + timing if r['unit'] == unit and r['completed'])
            live[unit] = local[unit] = {clock: first[clock] for clock in CLOCKS}
    # Stub source finalization uses the timed producer path. Capturing the full work in
    # development avoids deriving a cap from the abbreviated source record in the profile.
    local['producer_finalize'] = live['producer_finalize']
    return {'live': live, 'dry': local, 'live_plan': baseline.budget(schedule('live'), live),
            'dry_review_plan': baseline.budget(schedule('dry'), local, stub=True),
            'dry_candidate_plan': baseline.budget(schedule('seed'), local, stub=True)}


def verify_timing(dev):
    frozen, freeze_hash, identities = prior_evidence()
    calibration = bench.read(dev / 'manifest.json')
    baseline.verify_files(dev, calibration['hashes'])
    methods = bench.read(dev / 'methods.json')
    baseline.verify_files(HERE, methods['sources'])
    selection = bench.read(dev / 'selection.json')
    baseline.verify_files(dev, {'selection.json': bench.read(dev / 'selection-seal.json')['selection_sha256']})
    if selection['calibration_manifest_sha256'] != bench.checksum(dev / 'manifest.json'):
        raise ProtocolStop('The calibration selection does not bind to the calibration manifest')
    if selection['stop'] or not selection['selected']:
        raise ProtocolStop(f'Tier 2 stopped at calibration: {selection["stop"]}. No held-out dry run is authorized.')
    timing = bench.read(dev / 'timing/manifest.json')
    baseline.verify_files(dev / 'timing', timing['hashes'])
    if methods['tier_one_freeze_sha256'] != freeze_hash or (
            timing['calibration_selection_sha256'] != bench.checksum(dev / 'selection.json')):
        raise ProtocolStop('Development timing does not bind the selected methods')
    selected_identities = {engineering_identity(live_prompt_packet(row['packet'])['design_brief'])
                           for row in load_rows(dev / 'packets.jsonl')}
    if len(selected_identities) != 12 or selected_identities & identities:
        raise ProtocolStop('Calibration 2 is not disjoint from the prior fixture registry')
    identities.update(selected_identities)
    return frozen, freeze_hash, identities, selection


def isolated_score(out, remaining_wall_s):
    command = [sys.executable, '-u', str(HERE / 'bench.py'), 'score', '--input', str(out), '--bootstrap-seed', '73063']
    if remaining_wall_s <= 0:
        raise BudgetStop('Tier 2 dry-run wall plan was exhausted before scoring')
    result = invoke(command, '', HERE, remaining_wall_s)
    save(out / 'scoring_process.json', {**result, 'cpu_already_accounted_in_child_ledger': True})
    if result['failure']:
        raise ProtocolStop('Isolated scoring failed: ' + (result['stderr'].strip() or result['failure']))


def dry(args):
    if (args.fixture_seed, args.order_seed, args.bootstrap_seed) != (*FULL, bench.BOOTSTRAP):
        raise ProtocolStop('Tier 2 held-out dry-run seeds differ from the frozen schedule')
    dev, out = local_path(args.dev), local_path(args.out)
    frozen, freeze_hash, excluded, selection = verify_timing(dev)
    if (dev / 'freeze.json').exists():
        validate_freeze(dev / 'freeze.json')
        return
    measured = bench.read(dev / 'timing/budget.json')
    methods = {'version': 1, 'tier': 2, 'tier_one_freeze_sha256': freeze_hash, 'mechanisms': selection['selected'],
               'sources': baseline.files_hashes(HERE, (*METHODS, *WORKFLOW_SOURCES)),
               'sensitivity_inputs': frozen['sensitivity_inputs'],
               'calibration_manifest_sha256': bench.checksum(dev / 'manifest.json'),
               'selection_sha256': bench.checksum(dev / 'selection.json'),
               'timing_manifest_sha256': bench.checksum(dev / 'timing/manifest.json'),
               'seeds': {'held_out': FULL, 'bootstrap': bench.BOOTSTRAP}, 'sealed_at': stamp()}
    save(dev / 'heldout-methods.json', methods)
    out.mkdir(parents=True)
    seed, attempts = FULL[0], []
    candidate_plan = measured['dry_candidate_plan']
    plan = measured['dry_review_plan']
    while True:
        scope = f'seed-{seed}'
        binding = {clock: plan['total'][clock] + (len(attempts) + 1) * candidate_plan['total'][clock]
                   for clock in CLOCKS}
        candidate_ledger = TierLedger(out / 'ledger.jsonl', 0, candidate_plan, scope=scope, binding_total=binding)
        record = {'seed': seed, 'scope': scope}
        details = []
        try:
            packets, private, inputs, identities = build(seed, False, selection['selected'], excluded, candidate_ledger, details)
        except evidence.CorpusRejection as error:
            record.update(status='rejected', reason=str(error))
        except (ProtocolStop, BudgetStop) as error:
            append(out / 'seed_search.jsonl', dict(record, status='stopped', reason=str(error)))
            raise
        else:
            record['status'] = 'selected'
        finally:
            for item in details:
                append(out / 'cue_gate.jsonl', {'seed': seed, **item})
        record['budget_check'] = audit(candidate_ledger, candidate_plan, stub=True)
        append(out / 'seed_search.jsonl', record)
        attempts.append(record)
        if record['status'] == 'selected':
            break
        seed += 1
    ledger = TierLedger(out / 'ledger.jsonl', 0, plan, scope='mandatory', binding_total=binding)
    save(out / 'gate.json', {'status': 'PASS', 'fixtures': identities, 'selected_seed': seed,
                             'report_count': len(packets), 'engineering_disjoint': True,
                             'packet_sha256': bench.digest(encode(packets).encode()),
                             'reference_sha256': bench.digest(encode(private).encode())})
    save(out / 'score_inputs.json', {'plan': plan, 'setup': frozen['operational_setup'], 'binding_total': binding,
                                     'case_mix_weights': frozen['sensitivity_inputs']['case_mix_weights']})
    with tempfile.TemporaryDirectory(prefix='tier2-dry-', dir=out) as temp:
        collect(out, ledger, packets, private, inputs, Path(temp), freeze_hash=None, stub=True)
    audit(ledger, plan, stub=True)
    isolated_score(out, binding['wall_s'] - ledger.run_spent['wall_s'])
    ledger = TierLedger(out / 'ledger.jsonl', 0, plan, scope='mandatory', binding_total=binding)
    check = audit(ledger, plan, stub=True, post=True)
    rows = load_rows(out / 'ledger.jsonl')
    summary = bench.read(out / 'summary.json')
    if (check['calls'], check['solves'], summary['corpus']['reports'], summary['corpus']['missing_predictions']) != (0, 288, 288, 0):
        raise ProtocolStop('Tier 2 dry run coverage was incomplete')
    dry_budget = {'candidate_checks': attempts, 'collection_and_post': check,
                  'total': {clock: sum(r[clock] for r in rows) for clock in CLOCKS},
                  'total_cap': {clock: plan['total'][clock] + len(attempts) * candidate_plan['total'][clock] for clock in CLOCKS},
                  'calls': 0, 'stub_slots': 1248, 'solves': 576 * len(attempts) + 288}
    save(out / 'budget.json', dry_budget)
    seal_request(dev, out, methods, measured['live_plan'], seed, attempts, dry_budget)


def seal_request(dev, dry_dir, methods, plan, seed, attempts, budget):
    path = dev / 'plans/mandatory.json'
    save(path, plan)
    plan_hash = bench.checksum(path)
    freeze = {**methods, 'methods_sha256': bench.checksum(dev / 'heldout-methods.json'),
              'selected_fixture_seed': seed, 'attempts': attempts, 'plan_sha256': plan_hash,
              'dry_run': str(dry_dir.relative_to(HERE)), 'dry_budget': budget,
              'dry_hashes': baseline.files_hashes(dry_dir, ('gate.json', 'budget.json', 'seed_search.jsonl', 'cue_gate.jsonl',
                                                            'ledger.jsonl', 'scored.json', 'manifest.json',
                                                            'mandatory/manifest.json', 'scoring_process.json')),
              'sealed_at': stamp()}
    freeze_path = dev / 'freeze.json'
    save(freeze_path, freeze)
    binding = {'approved': True, 'freeze_sha256': bench.checksum(freeze_path), 'plan_sha256': plan_hash,
               'calls': 1248, **plan['total']}
    save(HERE / 'llm_call_request.json', {
        'purpose': 'Run the frozen Tier 2 hard-fault structural review comparison',
        'estimated_calls': 1248,
        'plan': 'One mandatory batch with 96 fresh producers, 288 calls each for S, Astra, Terra and R, '
                '288 production solves, 288 independent reference solves, 288 partial replays, isolated sealing and scoring.',
        'solves': 864, 'totals_minutes': {clock.replace('_s', '_min'): value / 60 for clock, value in plan['total'].items()},
        'per_call_caps_seconds': {unit: values for unit, values in plan['units'].items() if unit.startswith('call_')},
        'approval_path': 'approvals/full.json', 'approval_fields': binding, 'selected_seed': seed,
    })


def validate_freeze(path):
    if not path.is_file():
        raise ProtocolStop('Tier 2 collection requires a freeze sealed after a successful dry run')
    freeze = bench.read(path)
    verify_timing(path.parent)
    baseline.verify_files(HERE, freeze['sources'])
    baseline.verify_files(path.parent, {'heldout-methods.json': freeze['methods_sha256'],
                                       'plans/mandatory.json': freeze['plan_sha256']})
    baseline.verify_files(HERE / freeze['dry_run'], freeze['dry_hashes'])
    return freeze


def full(args):
    if (args.fixture_seed, args.order_seed) != FULL:
        raise ProtocolStop('Tier 2 held-out live seeds differ from the frozen schedule')
    freeze_path, authorization = local_path(args.freeze), local_path(args.approval)
    freeze = validate_freeze(freeze_path)
    plan = bench.read(freeze_path.parent / 'plans/mandatory.json')
    freeze_hash = bench.checksum(freeze_path)
    if not authorization.exists():
        raise ProtocolStop('The sealed 1,248-call Tier 2 plan requires one author approval')
    auth = bench.read(authorization)
    if not (auth.get('approved') is True and auth.get('freeze_sha256') == freeze_hash
            and auth.get('plan_sha256') == freeze['plan_sha256'] and auth.get('calls') == 1248
            and all(type(auth.get(clock)) in (int, float) and auth[clock] >= plan['total'][clock] for clock in CLOCKS)):
        raise ProtocolStop('Tier 2 authorization does not approve the exact plan and its binding totals')
    out = local_path(args.out)
    if (out / 'manifest.json').exists():
        if bench.read(out / 'manifest.json')['freeze_sha256'] != freeze_hash:
            raise ProtocolStop('Existing collection has a different freeze')
        return
    out.mkdir(parents=True)
    save(out / 'authorization.json', {'approval': auth, 'approved_plan': plan, 'freeze_path': str(freeze_path.relative_to(HERE))})
    frozen, _, excluded, selection = verify_timing(freeze_path.parent)
    ledger = TierLedger(out / 'ledger.jsonl', 1248, plan, scope='mandatory')
    with tempfile.TemporaryDirectory(prefix='tier2-live-', dir=out) as temp:
        scratch = Path(temp) / 'empty'
        scratch.mkdir()
        check_environment(ledger, scratch.parent, frozen)
        details = []
        try:
            packets, private, inputs, identities = build(freeze['selected_fixture_seed'], False, selection['selected'], excluded, ledger, details)
        finally:
            for item in details:
                append(out / 'cue_gate.jsonl', item)
        dry_gate = bench.read(HERE / freeze['dry_run'] / 'gate.json')
        if (identities != dry_gate['fixtures'] or bench.digest(encode(packets).encode()) != dry_gate['packet_sha256']
                or bench.digest(encode(private).encode()) != dry_gate['reference_sha256']):
            raise ProtocolStop('Live gated corpus differs from the selected dry-run corpus')
        save(out / 'gate.json', dry_gate)
        collect(out, ledger, packets, private, inputs, scratch, freeze_hash=freeze_hash, stub=False)
    audit(ledger, plan, stub=False)


def run(args):
    from amended_reporting import score

    try:
        if args.action == 'hard-dry-run':
            dry(args)
        elif args.action == 'hard-full':
            full(args)
        else:
            if args.bootstrap_seed != bench.BOOTSTRAP:
                raise ProtocolStop('Bootstrap seed differs from the frozen seed')
            score(local_path(args.input))
    except (BudgetStop, ProtocolStop, evidence.CorpusRejection) as error:
        destination = local_path(args.input if args.action == 'score' else args.out)
        if destination.is_dir():
            save(destination / 'blocked.json', {'stage': args.action, 'reason': str(error), 'timestamp': stamp(),
                                                'attempted_calls': sum(r['calls'] for r in load_rows(destination / 'ledger.jsonl'))})
        raise ProtocolStop(str(error)) from error
