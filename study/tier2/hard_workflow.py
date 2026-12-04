"""Tier 2 timings, budgeted collection, and approval boundary."""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time

import baseline_workflow as baseline
from baseline_recovery import live_prompt_packet
import bench
import evidence
from hard_calibration import DEV, FULL, HERE, check_environment, local_path, producer_prompt, sources, tier_one
from hard_corpus import build, engineering_identity
import scorer
from runtime import (CODEX_CATALOG, ROOT, SLOTS, BudgetStop, Ledger, ProtocolStop, append, encode, invoke,
                     load_rows, parse_vote, replay, save, stamp)
from validation import replay_disposition

CLOCKS = baseline.CLOCKS
WORKFLOW_SOURCES = ('hard_workflow.py', 'hard_reporting.py')
POST = {'assembly': {'assemble_block': 288}, 'scoring': {'scoring_overhead': 288},
        'release': {'release_overhead': 288}}


def schedule(kind):
    solve = {f'{engine}_{family}': 144 for engine in ('production', 'reference') for family in ('portal', 'beam')}
    gate = {**solve, 'fixture': 96, 'corpus_gate': 288}
    if kind == 'seed':
        return {'corpus': gate}
    corpus = {'producer_overhead': 96, 'call_producer': 96, 'producer_finalize': 96}
    if kind == 'live':
        corpus.update(gate, environment=1, codex_tool_catalog=1)
    return {'corpus': corpus, 'review': {unit: (144 if unit.startswith('replay_') else 288)
                                        for unit in bench.expected_plan(True)['review']},
            'sealing': {'seal_block': 288}, **POST}


class TierLedger(Ledger):
    """Enforce model-unit and run limits and preserve local cap deviations."""

    @contextmanager
    def measure(self, stage, unit, *, calls=0, multiplicity=1, **fields):
        budget = self.budget
        if budget is None:
            with super().measure(stage, unit, calls=calls, multiplicity=multiplicity, **fields) as observation:
                yield observation
            return
        stage_cap = budget['stages'][stage]
        unit_cap = budget['units'][unit]
        if self.units[stage, unit] + multiplicity > stage_cap['counts'][unit]:
            raise BudgetStop(f'Scheduled count exceeded for {stage}/{unit}')
        remaining = {clock: budget['total'][clock] - self.spent[clock][None] for clock in CLOCKS}
        if remaining['wall_s'] <= 0 or remaining['cpu_s'] < 0:
            raise BudgetStop(f'Binding total exhausted before {stage}/{unit}: {remaining}')
        window = min(unit_cap['wall_s'] * multiplicity, remaining['wall_s'])
        self.budget = None
        try:
            with super().measure(stage, unit, calls=calls, multiplicity=multiplicity, **fields) as (cost, _):
                yield cost, window
        finally:
            self.budget = budget
            row = self.rows[-1]
            if row['unit'] == unit and row['stage'] == stage:
                for clock in CLOCKS:
                    if self.spent[clock][None] > budget['total'][clock]:
                        amount = self.spent[clock][None] - budget['total'][clock]
                        raise BudgetStop(f'Binding total exceeded by {amount:.9f} {clock} at {stage}/{unit}')
                    measured = row[clock]
                    cap = unit_cap[clock] * multiplicity
                    if calls and (measured > cap or row.get('failure') == 'timeout'):
                        raise BudgetStop(f'Model call limit reached at {stage}/{unit}: {measured:.9f} of {cap:.9f} {clock}')
                    for level, observed, limit in (('unit', measured, cap),
                                                    ('stage', self.spent[clock][stage], stage_cap[clock])):
                        if not calls and observed > limit:
                            append(self.path.parent / 'budget_deviations.jsonl',
                                   {'event': row['event'], 'stage': stage, 'unit': unit, 'scope': self.scope,
                                    'clock': clock, 'level': level, 'measured_s': observed, 'cap_s': limit,
                                    'excess_s': observed - limit})


def source_records(out, ledger, inputs, scratch, *, stub):
    calls = {}
    for owner, (family, brief, prod) in inputs.items():
        keys = {'id': owner, 'family': family}
        with ledger.measure('corpus', 'producer_overhead', **keys):
            prompt = producer_prompt(brief, prod)
            expected = sources(family, brief, prod)
        reply = bench.dispatch(ledger, calls, out, 'corpus', 'producer', prompt, scratch, **keys,
                               stub=expected if stub else None)
        with ledger.measure('corpus', 'producer_finalize', **keys):
            proposal = bench.normalized_proposal(reply)
            table, report, repairs, fallback = evidence.normalize(brief, prod, proposal)
            if table != expected['submitted_response_table'] or report != expected['report']:
                raise ProtocolStop('Producer normalization changed the gated clean report')
            receipt = (evidence.screen(brief, proposal.get('submitted_response_table'), proposal.get('report'))
                       if isinstance(proposal, dict) else {'status': 'FAIL', 'reason': 'no_scoreable_proposal'})
            append(out / 'sources.jsonl', {'fixture': owner, 'family': family, 'proposal': proposal,
                                          'normalize_repairs': repairs, 'normalize_fallback': fallback,
                                          'screen': receipt, 'producer_session': reply['session'], 'stub': stub})


def time_roles(dev, frozen, selection):
    from hard_reporting import score_payload, package

    out = dev / 'timing'
    if (out / 'manifest.json').exists():
        baseline.verify_files(out, bench.read(out / 'manifest.json')['hashes'])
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
               'Sol': timing_packets[0]['id'], 'Claude': timing_packets[1]['id'],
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
        for role in ('Sol', 'Claude', 'R'):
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
    if len(sessions) != 40 or len(set(sessions)) != 40:
        raise ProtocolStop('Timing and calibration sessions are not distinct')
    validate_shared_setup(dev, frozen, ledger)
    profile_paths(dev, out, receipts, frozen['operational_setup'], score_payload, package)
    measured = timing_measurements(dev, out)
    save(out / 'budget.json', measured)
    save(out / 'manifest.json', {'version': 1, 'tier': 2, 'calibration_selection_sha256': bench.checksum(dev / 'selection.json'),
                                 'hashes': baseline.files_hashes(out, ('ledger.jsonl', 'calls.jsonl', 'timing_packets.json',
                                                                       'timing_votes.json', 'budget.json', 'profile_ledger.jsonl')),
                                 'sealed_at': stamp()})


def validate_shared_setup(dev, frozen, ledger):
    packets = {row['id']: row['packet'] for row in load_rows(dev / 'packets.jsonl')}
    for arm in ('common', 'S', 'C', 'R'):
        with ledger.measure('setup_validation', 'validate_' + arm, policy=arm):
            asset = bench.read(ROOT / 'runs/dev/operational_setup' / arm / 'config.json')
            items = ROOT / 'runs/dev/operational_setup' / arm
            if sum(p.stat().st_size for p in items.iterdir() if p.is_file()) != frozen['operational_setup'][arm]['bytes']:
                raise ProtocolStop('Shared setup artifact differs from its recorded size')
            scorer.verify_setup(arm, asset, packets, {}, evidence.screen, replay_disposition)
            if arm == 'R' and any(asset['extraction']['claim_id'] not in p['submitted_response_table']
                                  for p in packets.values()):
                raise ProtocolStop('Shared replay configuration cannot locate the checked claim')


def profile_paths(dev, timing, measured_receipts, setup, score_payload, package):
    """Time the full ledger, seal, post-processing, and packaging using development copies."""
    with tempfile.TemporaryDirectory(prefix='tier2-profile-', dir=timing) as temp:
        run = Path(temp)
        ledger = TierLedger(run / 'ledger.jsonl', 0, scope='mandatory')
        block = run / 'mandatory'
        block.mkdir()
        maps = {r['id']: r for r in load_rows(dev / 'packets.jsonl')}
        private = load_rows(dev / 'reference.jsonl')
        choices = {(r['family'], r['class']): r for r in private}
        src = {r['family']: r for r in load_rows(dev / 'sources.jsonl')}
        receipt_by_family = {maps[k]['family']: v for k, v in measured_receipts.items()}
        profiles, labels, receipts = [], [], {}
        for family in ('portal', 'beam'):
            for i in range(48):
                owner = f'timing-{family}-{i}'
                source = src[family]
                with ledger.measure('corpus', 'call_producer', stub=True, id=owner, slot='producer'):
                    append(block / 'calls.jsonl', {'id': owner, 'role': 'producer', 'response': {'session': None}})
                with ledger.measure('corpus', 'producer_finalize', id=owner):
                    append(block / 'sources.jsonl', dict(source, fixture=owner, screen={'status': 'PASS'}))
                for variant in ('clean', 'covered', 'uncovered'):
                    label = choices[family, variant]
                    identifier = f'{owner}-{variant}'
                    profiles.append(dict(maps[label['id']], id=identifier))
                    labels.append(dict(label, id=identifier, fixture=owner))
                    receipt = receipt_by_family[family][0]
                    receipts[identifier] = (dict(receipt, status='discrepancy' if variant == 'covered' else 'match'), None)
        baseline.block_files(block, profiles, labels)
        bench.review_all(block, ledger, None, {}, profiles, FULL[1], set(), stub=True, saved_receipts=receipts)
        # Use the actual transcript byte sizes when timing validation, sealing and release.
        transcript = {r['role']: r['response'] for d in (dev, timing) for r in load_rows(d / 'calls.jsonl')}
        for row in load_rows(block / 'calls.jsonl'):
            row['response'] = dict(transcript[row['role']], session=None, stub=True)
            append(block / 'profile-calls.jsonl', row)
        (block / 'profile-calls.jsonl').replace(block / 'calls.jsonl')
        baseline.seal_block(block, 'mandatory', ledger, profiles, stub=True, producers=96)
        manifest = baseline.assemble(run, ledger, ('mandatory',), stub=True)
        manifest.update(tier=2, version=3, fixtures=96, trials=288)
        save(run / 'manifest.json', manifest)
        summary = score_payload(run, ledger, manifest, setup)
        package(run, ledger, manifest, summary)
        shutil.copyfile(run / 'ledger.jsonl', timing / 'profile_ledger.jsonl')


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
    frozen, freeze_hash, identities = tier_one()
    calibration = bench.read(dev / 'manifest.json')
    baseline.verify_files(dev, calibration['hashes'])
    methods = bench.read(dev / 'methods.json')
    baseline.verify_files(HERE, methods['sources'])
    selection = bench.read(dev / 'selection.json')
    if selection['calibration_manifest_sha256'] != bench.checksum(dev / 'manifest.json'):
        raise ProtocolStop('The calibration selection does not bind to the calibration manifest')
    if selection['stop'] or not selection['selected']:
        raise ProtocolStop(f'Tier 2 stopped at calibration: {selection["stop"]}. No held-out dry run is authorized.')
    timing = bench.read(dev / 'timing/manifest.json')
    baseline.verify_files(dev / 'timing', timing['hashes'])
    if methods['tier_one_freeze_sha256'] != freeze_hash or (
            timing['calibration_selection_sha256'] != bench.checksum(dev / 'selection.json')):
        raise ProtocolStop('Development timing does not bind the selected methods')
    identities.update(engineering_identity(live_prompt_packet(row['packet'])['design_brief'])
                      for directory in (ROOT / 'runs/dev', ROOT / 'runs/full', dev)
                      for row in load_rows(directory / 'packets.jsonl'))
    return frozen, freeze_hash, identities, selection


def finalize_block(out, ledger, packets, freeze_hash, stub):
    calls = load_rows(out / 'calls.jsonl')
    sources = load_rows(out / 'sources.jsonl')
    producer_ids = {r['fixture'] for r in sources}
    if len(producer_ids) != 96 or Counter(r['id'] for r in calls if r['role'] == 'producer') != dict.fromkeys(producer_ids, 1):
        raise ProtocolStop('Producer schedule does not match the corpus')
    predictions = load_rows(out / 'predictions.jsonl')
    rng = random.Random(FULL[1])
    expected = list(packets)
    rng.shuffle(expected)
    order = []
    for item in expected:
        roles = ['S', 'Astra', 'Terra', 'R']
        rng.shuffle(roles)
        order.append((item['id'], roles))
    if [(p['id'], p['slot_order']) for p in predictions] != order:
        raise ProtocolStop('Seeded review order does not match the predictions')
    prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    review = {(p['id'], role): bench.digest((prompt + encode(dict(item['packet'], replay_receipt=p['receipt'])
                                                 if role == 'R' else item['packet'])).encode('utf-8'))
              for item, p in zip(expected, predictions, strict=True) for role in ('S', 'Astra', 'Terra', 'R')}
    if any(row['prompt_sha256'] != review[row['id'], row['role']] for row in calls if row['role'] != 'producer'):
        raise ProtocolStop('A reviewer prompt differs from the isolated packet')
    if not stub:
        sessions = [(SLOTS[r['role']][0], r['response']['session']) for r in calls if r['response']['session']]
        if len(sessions) != len(set(sessions)):
            raise ProtocolStop('A hosted session was reused')
    baseline.seal_block(out, 'mandatory', ledger, packets, freeze_hash=freeze_hash, stub=stub, producers=96)


def collect(out, ledger, packets, private, inputs, scratch, *, freeze_hash, stub):
    block = out / 'mandatory'
    block.mkdir()
    baseline.block_files(block, packets, private)
    source_records(block, ledger, inputs, scratch, stub=stub)
    bench.review_all(block, ledger, scratch, {}, packets, FULL[1], set(), stub=stub)
    finalize_block(block, ledger, packets, freeze_hash, stub)
    manifest = baseline.assemble(out, ledger, ('mandatory',), freeze_hash=freeze_hash, stub=stub, order_seed=FULL[1])
    manifest.update(tier=2, version=3, fixtures=96)
    save(out / 'manifest.json', manifest)


def audit(ledger, plan, *, stub, post=False):
    needed = {stage for stage in plan['stages'] if post or stage not in ('scoring', 'release')}
    planned = {(stage, unit): n for stage in needed for unit, n in plan['stages'][stage]['counts'].items()}
    if ledger.units != planned:
        missing = Counter(planned) - ledger.units
        extra = ledger.units - Counter(planned)
        raise ProtocolStop(f'Work-unit schedule mismatch. Missing {missing}; extra {extra}')
    if stub and any(row['calls'] or row.get('failure') for row in ledger.rows):
        raise ProtocolStop('Unexpected attempted model call or infrastructure failure in dry run')
    return {'observed': {c: ledger.spent[c][None] for c in CLOCKS}, 'cap': plan['total'],
            'calls': sum(r['calls'] for r in ledger.rows), 'solves': sum(r.get('solves', 0) for r in ledger.rows)}


def isolated_score(out):
    command = [sys.executable, '-u', str(HERE / 'bench.py'), 'score', '--input', str(out), '--bootstrap-seed', '73063']
    result = invoke(command, '', HERE, 3600)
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
               'sources': baseline.files_hashes(HERE, WORKFLOW_SOURCES),
               'calibration_manifest_sha256': bench.checksum(dev / 'manifest.json'),
               'selection_sha256': bench.checksum(dev / 'selection.json'),
               'timing_manifest_sha256': bench.checksum(dev / 'timing/manifest.json'),
               'seeds': {'held_out': FULL, 'bootstrap': bench.BOOTSTRAP}, 'sealed_at': stamp()}
    save(dev / 'heldout-methods.json', methods)
    out.mkdir(parents=True)
    seed, attempts = FULL[0], []
    candidate_plan = measured['dry_candidate_plan']
    while True:
        scope = f'seed-{seed}'
        candidate_ledger = TierLedger(out / 'ledger.jsonl', 0, candidate_plan, scope=scope)
        record = {'seed': seed, 'scope': scope}
        try:
            packets, private, inputs, identities = build(seed, False, selection['selected'], excluded, candidate_ledger)
        except evidence.CorpusRejection as error:
            record.update(status='rejected', reason=str(error))
        else:
            record['status'] = 'selected'
        record['budget_check'] = audit(candidate_ledger, candidate_plan, stub=True)
        append(out / 'seed_search.jsonl', record)
        attempts.append(record)
        if record['status'] == 'selected':
            break
        seed += 1
    plan = measured['dry_review_plan']
    ledger = TierLedger(out / 'ledger.jsonl', 0, plan, scope='mandatory')
    save(out / 'gate.json', {'status': 'PASS', 'fixtures': identities, 'selected_seed': seed,
                             'report_count': len(packets), 'engineering_disjoint': True,
                             'packet_sha256': bench.digest(encode(packets).encode()),
                             'reference_sha256': bench.digest(encode(private).encode())})
    save(out / 'score_inputs.json', {'plan': plan, 'setup': frozen['operational_setup']})
    with tempfile.TemporaryDirectory(prefix='tier2-dry-', dir=out) as temp:
        collect(out, ledger, packets, private, inputs, Path(temp), freeze_hash=None, stub=True)
    audit(ledger, plan, stub=True)
    isolated_score(out)
    ledger = TierLedger(out / 'ledger.jsonl', 0, plan, scope='mandatory')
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
              'dry_hashes': baseline.files_hashes(dry_dir, ('gate.json', 'budget.json', 'seed_search.jsonl',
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
        'plan': 'One mandatory batch with 96 fresh producers, 288 calls each for S, Sol, Claude and R, '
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
        packets, private, inputs, identities = build(freeze['selected_fixture_seed'], False, selection['selected'], excluded, ledger)
        dry_gate = bench.read(HERE / freeze['dry_run'] / 'gate.json')
        if (identities != dry_gate['fixtures'] or bench.digest(encode(packets).encode()) != dry_gate['packet_sha256']
                or bench.digest(encode(private).encode()) != dry_gate['reference_sha256']):
            raise ProtocolStop('Live gated corpus differs from the selected dry-run corpus')
        save(out / 'gate.json', dry_gate)
        collect(out, ledger, packets, private, inputs, scratch, freeze_hash=freeze_hash, stub=False)
    audit(ledger, plan, stub=False)


def run(args):
    from hard_reporting import score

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
