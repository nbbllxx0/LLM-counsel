"""The calibrated packet cue gate. Inputs are rendered evidence and existing solves."""
from itertools import combinations, permutations
from math import dist, hypot

from evidence import UNITS


def length(brief):
    return max(dist(a, b) for a, b in combinations(brief['nodes_m'].values(), 2))


def components(case):
    return {(kind, tag, dof): value for kind, loads in case.items()
            for tag, vector in loads.items() for dof, value in enumerate(vector) if value}


def applied(model):
    load_cases = {name: components(case) for name, case in model['load_cases'].items()}
    fields = sorted({key for case in load_cases.values() for key in case})
    return {name: {key: sum(factor * load_cases[case].get(key, 0.) for case, factor in factors.items())
                   for key in fields} for name, factors in model['combinations'].items()}


def load_vector(model, loads, span):
    nodes = model['nodes_m']
    forces = {node: [loads.get(('nodal', node, i), 0.) for i in range(3)] for node in nodes}
    for tag, (i, j, *_) in model['members'].items():
        x, y = (nodes[j][k] - nodes[i][k] for k in range(2))
        member_length = hypot(x, y)
        qx, qy = (loads.get(('uniform', tag, dof), 0.) for dof in range(2))
        fx, fy = .5 * (x * qx - y * qy), .5 * (y * qx + x * qy)
        for node, sign in ((i, 1), (j, -1)):
            for dof, force in enumerate((fx, fy, sign * qy * member_length**2 / 12)):
                forces[node][dof] += force
    return [forces[node][dof] / (span if dof == 2 else 1) for node in sorted(nodes)
            for dof in range(3) if not model['restrained_dofs'].get(node, [0, 0, 0])[dof]]


def pair_residual(x, y):
    nx, ny = hypot(*x), hypot(*y)
    if not nx or not ny:
        return 0.
    u, v = [a / nx for a in x], [b / ny for b in y]
    return min(dist(u, v), dist(u, [-b for b in v]))


def load_checks(model, span):
    loads = applied(model)
    physical = {name: [x / (span if kind == 'nodal' and dof == 2 else 1)
                       for (kind, _, dof), x in field.items()] for name, field in loads.items()}
    assembled = {name: load_vector(model, field, span) for name, field in loads.items()}
    return [{'pair': [a, b], 'physical_residual': pair_residual(physical[a], physical[b]),
             'assembled_residual': pair_residual(assembled[a], assembled[b]),
             'different_pattern': {k for k, v in loads[a].items() if v} !=
                                  {k for k, v in loads[b].items() if v}}
            for a, b in combinations(sorted(loads), 2)]


def fixture_checks(brief, reference, span):
    vectors = {name: [result['displacement'][node][dof] / (span if dof < 2 else 1)
                      for node in sorted(brief['nodes_m']) for dof in range(3)]
               for name, result in reference.items()}
    return [{**row, 'displacement_residual': pair_residual(*(vectors[k] for k in row['pair']))}
            for row in load_checks(brief, span)]


def valid_pairs(rows):
    return all(row['different_pattern'] and all(value > 1e-8 for key, value in row.items()
                                               if key.endswith('_residual')) for row in rows)


def visible_inventory(packet):
    """Canonical raw quantities and scales. Claim aliases have one source ID."""
    brief, submitted = packet['design_brief'], packet['submitted_model']
    load_groups, factor_groups = {}, {}
    scales = {1.: 'identity'}
    bases = {}

    def base(unit, source, number):
        bases.setdefault(unit, {})[source] = number

    def add_scale(number, source):
        if number:
            scales.setdefault(number, source)

    for layer, model in (('brief', brief), ('model', submitted)):
        for tag, xyz in model['nodes_m'].items():
            for dof, number in enumerate(xyz):
                base('mm', ('node_coordinate', tag, dof), number * 1000)
        for name, case in model['load_cases'].items():
            for key, number in components(case).items():
                source = (layer, name, *key)
                load_groups.setdefault(key, {})[source] = number
                kind, _, dof = key
                if kind == 'nodal':
                    base('kN·m' if dof == 2 else 'kN', ('nodal_input', name, key, number), number / 1000)
        for combo, factors in model['combinations'].items():
            for case, factor in factors.items():
                add_scale(factor, (layer, combo, case))
                if factor:
                    add_scale(1 / factor, (layer, combo, case, 'reciprocal'))
                factor_groups.setdefault(case, {})[layer, combo, case] = factor

    for group in (*load_groups.values(), *factor_groups.values()):
        for (a, x), (b, y) in permutations(group.items(), 2):
            if y:
                add_scale(x / y, (a, b))
    for claim, number in packet['submitted_response_table'].items():
        row = packet['report'][claim]
        base(row['units'], ('claim', claim), (number, row['value']))
    return bases, scales


def scalar_check(inventory, targets):
    bases, scales = inventory
    tested, failures = 0, []
    for claim, unit, precision, target in targets:
        tolerance = max(UNITS[unit] / 2, .005 * abs(target))
        witness = None
        for source, shown in bases.get(unit, {}).items():
            if source == ('claim', claim):
                continue
            # Both renderings of a claim are visible, with shared source eligibility.
            for value in set(shown if isinstance(shown, tuple) else (shown,)):
                for factor, factor_source in scales.items():
                    tested += 1
                    residual = abs(value * factor - target)
                    if residual <= tolerance and (witness is None or residual < witness['residual']):
                        witness = dict(claim=claim, precision=precision, target=target, base=source, value=value,
                                       scale=factor, scale_source=factor_source, residual=residual, tolerance=tolerance)
        if witness:
            failures.append(witness)
    return {'paths_tested': tested, 'witnesses': failures}


def report_targets(packet):
    return [(claim, packet['report'][claim]['units'], precision, number)
            for claim, high in packet['submitted_response_table'].items()
            for precision, number in [('table', high), ('report', packet['report'][claim]['value'])]]
