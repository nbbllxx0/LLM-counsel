"""Run the operator-directed Tier 1 zero-call prerequisite using the frozen methods."""

from pathlib import Path
import sys
import tempfile

import baseline_workflow as baseline
import bench
import runtime as rt


def dry_run(out, freeze):
    if (out / 'budget.json').exists():
        return
    out.mkdir()
    measured = freeze['observed']['dry']
    caps = baseline.plan(measured, baseline.SCOPES, stub=True)
    selected, arrays, seed_cap, binding = baseline.seed_search(out, freeze, caps, dict.fromkeys(baseline.CLOCKS, 0.0))
    attempts = rt.load_rows(out / 'seed_search.jsonl')
    if selected != freeze['selected_fixture_seed'] or attempts != freeze['seed_attempts']:
        raise rt.ProtocolStop('The zero-call search does not reproduce the frozen corpus selection')
    with tempfile.TemporaryDirectory(prefix='operator-dry-', dir=rt.ROOT / '.isolated') as temporary:
        scratch = Path(temporary) / 'empty'
        scratch.mkdir()
        baseline.collect_blocks(out, caps, selected, scratch=scratch, arrays=arrays, stub=True, binding_total=binding)
    rt.save(out / 'dry_score_inputs.json', {'caps': caps['blocks']['post'], 'setup': freeze['operational_setup'],
            'binding_total': binding, 'case_mix_weights': freeze['sensitivity_inputs']['case_mix_weights']})
    remaining = binding['wall_s'] - sum(row['wall_s'] for row in rt.load_rows(out / 'ledger.jsonl'))
    if remaining <= 0:
        raise rt.BudgetStop('The zero-call prerequisite exhausted its binding wall budget')
    command = [sys.executable, '-u', str(rt.ROOT / 'bench.py'), 'score', '--input', str(out),
               '--bootstrap-seed', str(bench.BOOTSTRAP)]
    result = rt.invoke(command, '', rt.ROOT, remaining)
    rt.save(out / 'dry_scoring_process.json', result)
    if result['failure']:
        raise rt.ProtocolStop(f'Isolated dry scoring failed: {result["stderr"] or result["failure"]}')
    rows = rt.load_rows(out / 'ledger.jsonl')
    scopes = {**caps['blocks'], **{item['ledger_scope']: seed_cap for item in attempts}}
    checks = baseline.audit_dry(out, rows, attempts, scopes)
    if any(sum(row[clock] for row in rows) > binding[clock] for clock in baseline.CLOCKS):
        raise rt.BudgetStop('The zero-call prerequisite exceeded a binding time total')
    rt.save(out / 'budget.json', {'checks': checks, 'total_caps': binding})


if __name__ == '__main__':
    freeze = baseline.validate_freeze(rt.ROOT / 'runs/dev/freeze.json')
    dry_run(rt.ROOT / 'runs/dry-operator', freeze)
