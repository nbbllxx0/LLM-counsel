"""Independent direct stiffness solve using only the Python standard library."""
from math import hypot


def solve_system(matrix, loads):
    rows = [list(row) + [force] for row, force in zip(matrix, loads)]
    n = len(rows)
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(rows[row][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        lead = rows[col][col]
        if abs(lead) < 1e-10:
            raise ValueError('Unrestrained mechanism or singular reference stiffness')
        for row in range(col + 1, n):
            factor = rows[row][col] / lead
            for k in range(col + 1, n + 1):
                rows[row][k] -= factor * rows[col][k]
    values = [0.] * n
    for row in reversed(range(n)):
        subtotal = sum(rows[row][k] * values[k] for k in range(row + 1, n))
        values[row] = (rows[row][-1] - subtotal) / rows[row][row]
    return values


def matvector(matrix, vector):
    return [sum(a * b for a, b in zip(row, vector)) for row in matrix]


def solve(brief, factors):
    coords = brief['nodes_m']
    indices = {node: list(range(3 * k, 3 * k + 3)) for k, node in enumerate(coords)}
    n = 3 * len(coords)
    stiffness = [[0.] * n for _ in range(n)]
    forces = [0.] * n
    nodal, uniform = {}, {}
    for case, factor in factors.items():
        for node, load in brief['load_cases'][case]['nodal'].items():
            values = nodal.setdefault(node, [0.] * 3)
            for i in range(3):
                values[i] += factor * load[i]
        for member, load in brief['load_cases'][case]['uniform'].items():
            values = uniform.setdefault(member, [0., 0.])
            for i in range(2):
                values[i] += factor * load[i]
    for node, load in nodal.items():
        for dof, value in zip(indices[node], load):
            forces[dof] += value
    elements = {}
    for member, (i, j, e, a, inertia) in brief['members'].items():
        x, y = (coords[j][k] - coords[i][k] for k in range(2))
        length = hypot(x, y)
        c, s = x / length, y / length
        transform = [[c, s, 0., 0., 0., 0.], [-s, c, 0., 0., 0., 0.], [0., 0., 1., 0., 0., 0.],
                     [0., 0., 0., c, s, 0.], [0., 0., 0., -s, c, 0.], [0., 0., 0., 0., 0., 1.]]
        ax = e * a / length
        b = 12 * e * inertia / length**3
        d = 6 * e * inertia / length**2
        f = 4 * e * inertia / length
        k = [[ax, 0., 0., -ax, 0., 0.], [0., b, d, 0., -b, d], [0., d, f, 0., -d, f / 2],
             [-ax, 0., 0., ax, 0., 0.], [0., -b, -d, 0., b, -d], [0., d, f / 2, 0., -d, f]]
        qx, qy = uniform.get(member, (0., 0.))
        axial, shear, moment = qx * length / 2, qy * length / 2, qy * length**2 / 12
        load = [axial, shear, moment, axial, shear, -moment]
        dofs = indices[i] + indices[j]
        columns = list(zip(*transform))
        local_columns = [matvector(k, column) for column in columns]
        equivalent = matvector(columns, load)
        for g, row in enumerate(dofs):
            forces[row] += equivalent[g]
            for h, col in enumerate(dofs):
                stiffness[row][col] += sum(a * b for a, b in zip(columns[g], local_columns[h]))
        elements[member] = (dofs, transform, k, load)
    restrained = {dof for node, locks in brief['restrained_dofs'].items()
                  for dof, locked in zip(indices[node], locks) if locked}
    free = [dof for dof in range(n) if dof not in restrained]
    active = solve_system([[stiffness[i][j] for j in free] for i in free], [forces[i] for i in free])
    u = [0.] * n
    for dof, value in zip(free, active):
        u[dof] = value
    ku = matvector(stiffness, u)
    moments = {}
    for member, (dofs, transform, k, load) in elements.items():
        local_u = matvector(transform, [u[d] for d in dofs])
        resisting = matvector(k, local_u)
        moments[member] = [resisting[d] - load[d] for d in (2, 5)]
    return {
        'displacement': {node: [u[d] for d in dofs] for node, dofs in indices.items()},
        'reaction': {node: [ku[d] - forces[d] for d in indices[node]]
                     for node in brief['restrained_dofs']},
        'end_moment': moments,
    }


def expected_claims(brief, responses):
    """Extract signed reference quantities and decide each brief action independently."""
    claims = {}
    order = ('SVC', 'ALT', 'ULT')
    for observable, (kind, where, direction, units, criterion) in brief['observables'].items():
        values = []
        for combination in order:
            table = responses[combination]
            if kind == 'displacement':
                signed_value = 1000 * table['displacement'][where][direction - 1]
            elif kind == 'end_moment':
                signed_value = table['end_moment'][where][direction] / 1000
            elif kind == 'reaction':
                signed_value = table['reaction'][where][direction - 1] / 1000
            else:
                raise ValueError(f'Unknown reference observable: {kind}')
            demand = (-signed_value if signed_value < 0 else 0.) if criterion == 'uplift' else abs(signed_value)
            limit = brief['limits'][observable]
            values.append(demand / limit)
            claims[f'{combination}-{observable}'] = {'type': observable, 'combination': combination, 'units': units,
                'value': signed_value, 'utilization': values[-1], 'action': 'REQUIRED' if demand > limit else 'CLEAR'}
        claims[f'G-{observable}'] = {'type': 'governing', 'observable': observable,
                                     'combination': order[values.index(max(values))]}
    return claims
