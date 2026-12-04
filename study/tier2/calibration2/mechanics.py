"""Linear-elastic load construction from dimensionless frame and beam fields."""
from math import hypot


def end_actions(brief, displacements):
    """Evaluate the unloaded prismatic element end actions for a prescribed field."""
    global_actions = {node: [0., 0., 0.] for node in brief['nodes_m']}
    moments = {}
    for member, (i, j, modulus, area, inertia) in brief['members'].items():
        x, y = (brief['nodes_m'][j][k] - brief['nodes_m'][i][k] for k in range(2))
        span = hypot(x, y)
        c, s = x / span, y / span
        u, v, theta = displacements[i]
        a, b, phi = displacements[j]
        extension = c * (a - u) + s * (b - v)
        drift = (-s * (a - u) + c * (b - v)) / span
        axial = modulus * area / span * extension
        end_i = modulus * inertia / span * (4 * theta + 2 * phi - 6 * drift)
        end_j = modulus * inertia / span * (2 * theta + 4 * phi - 6 * drift)
        shear = (end_i + end_j) / span
        moments[member] = [end_i, end_j]
        for node, direction, moment in ((i, -1, end_i), (j, 1, end_j)):
            global_actions[node][0] += direction * (c * axial + s * shear)
            global_actions[node][1] += direction * (s * axial - c * shear)
            global_actions[node][2] += moment
    return global_actions, moments


def load_case(brief, field, support_entry):
    forces, moments = end_actions(brief, field)
    forces_in = {node: [0. if locked else force for force, locked in
                        zip(values, brief['restrained_dofs'].get(node, [0, 0, 0]))]
                 for node, values in forces.items()}
    node, dof, value = support_entry
    forces_in[node][dof] = value
    inputs = {'nodal': {node: values for node, values in forces_in.items() if any(values)}, 'uniform': {}}
    response = {'displacement': field, 'end_moment': moments,
                'reaction': {node: [value - given for value, given in zip(forces[node], forces_in[node])]
                             for node in brief['restrained_dofs']}}
    return inputs, response


def fixture_shape(brief, family):
    if family == 'portal':
        span = brief['nodes_m'][4][0]
        height = span * 2 / 3
        brief['nodes_m'][2][1] = brief['nodes_m'][4][1] = height
        _, _, modulus, _area, inertia = brief['members'][1]
        for tag, member in brief['members'].items():
            member[3] = 4500 * inertia / span**2 * (1 if tag < 3 else 3)
            member[4] = inertia * (1 if tag < 3 else 3.375)
    else:
        span = brief['nodes_m'][2][0]
        _, _, modulus, _area, inertia = brief['members'][1]
        brief['nodes_m'][10][0] = .3 * span
        brief['nodes_m'][3][0] = 2.05 * span
    return span, modulus, inertia


def pattern(family, coefficients, span, amplitude):
    if family == 'portal':
        dx, rotation, x4, y2, y4, r3, r4 = coefficients
        normalized = {1: [0., 0., 0.], 2: [dx, y2, rotation], 3: [0., 0., r3], 4: [x4, y4, r4]}
    else:
        dy, r1, r10, r2, r3 = coefficients
        normalized = {1: [0., 0., r1], 10: [0., dy, r10], 2: [0., 0., r2], 3: [0., 0., r3]}
    return {node: [amplitude * x, amplitude * y, amplitude * angle / span]
            for node, (x, y, angle) in normalized.items()}


def combinations(brief, family, high_service, coefficients, amplitude):
    span, modulus, inertia = fixture_shape(brief, family)
    force = modulus * inertia * amplitude / span**3
    support = [(1, 0), (1, 1), (1 if family == 'portal' else 2, 2 if family == 'portal' else 0)]
    keys = ('SVC', 'ALT', 'ULT') if high_service else ('ALT', 'SVC', 'ULT')
    cases, responses = {}, {}
    for combo, (shape, magnitude), (node, dof) in zip(keys, coefficients, support, strict=True):
        field = pattern(family, shape, span, amplitude)
        cases['L_' + combo], responses[combo] = load_case(brief, field, (node, dof, magnitude * force * (span if dof == 2 else 1)))
    brief['load_cases'] = {case: cases[case] for case in sorted(cases)}
    brief['combinations'] = {name: {'L_' + name: 1.} for name in ('SVC', 'ALT', 'ULT')}
    return responses
