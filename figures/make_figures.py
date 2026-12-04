"""Result figures for the replay-versus-council study.

Every plotted value is read from the sealed result files of the baseline stage
(Tier 1 standard faults and Tier 2 hard faults). Counts that the summaries state
are recomputed from the per-report records and must agree before anything is drawn.

Run: python make_figures.py   (needs matplotlib and numpy)
Writes fig_<name>.pdf (vector) and fig_<name>.png (200 dpi preview) beside this script.
All text is 7 pt or larger at print size, and the layout check refuses text that
overlaps other text, leaves the canvas, or is crossed by a drawn line or marker.
"""
import json
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgb
from matplotlib.legend_handler import HandlerTuple
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.transforms import ScaledTranslation

HERE = Path(__file__).resolve().parent
RUN = HERE.parent
BASE = RUN / 'study'
T1 = BASE / 'runs' / 'full'
T2 = BASE / 'tier2' / 'calibration2' / 'runs' / 'full'
CAL2 = BASE / 'tier2' / 'calibration2' / 'runs' / 'dev'
# Post hoc receipt comparators of the revision, scored from the stored hard-fault records (no model call).
POSTHOC = RUN / 'revisions' / 'upgrade0' / 'results'
# Unchecked-stratum false-release contrasts of the second revision (no model call), checked against the seal.
REV_B11 = RUN / 'revisions' / 'upgrade1' / 'results'

DATA = {
    't2_summary': T2 / 'summary.json',
    't2_results': T2 / 'results.jsonl',
    't2_fixtures': T2 / 'fixture_level_primary_observations.jsonl',
    't2_case_mix': T2 / 'case_mix_scenarios.jsonl',
    't1_summary': T1 / 'summary.json',
    'cal2_selection': CAL2 / 'selection.json',
    'posthoc_records': POSTHOC / 'revision_predictions.jsonl',
    'posthoc_summary': POSTHOC / 'revision_analysis.json',
    'b11_summary': REV_B11 / 'revision.json',
    'b11_records': REV_B11 / 'revision_b11_observations.jsonl',
}

# One colour and one name per policy or model, in every figure (Okabe-Ito palette).
COL = {'S': '#5E5E5E', 'C': '#E69F00', 'R': '#0072B2', 'Astra': '#CC79A7', 'Terra': '#009E73',
       'Rule': '#000000', 'Override': '#D55E00'}
SHORT = {'S': 'S', 'C': 'C', 'R': 'R', 'Astra': 'gpt-6-astra', 'Terra': 'gpt-6.1-terra',
         'Rule': 'Receipt rule', 'Override': 'S + override'}
LONG = {
    'S': 'S, single verifier (gpt-6.1-sol)',
    'C': 'C, three-model council',
    'R': 'R, replay-assisted verifier (gpt-6.1-sol)',
    'Astra': 'gpt-6-astra alone',
    'Terra': 'gpt-6.1-terra alone',
    'Rule': 'Receipt rule (post hoc)',
    'Override': 'S + override (post hoc)',
}
# Keys of the post hoc policies in the revision records.
POSTHOC_KEY = {'Rule': 'receipt_only', 'Override': 'S_with_receipt_override'}
TXT = '#1a1a1a'
SUB = '#555555'
GRID = '#d9d9d9'
CM = 1 / 2.54
FULL = 17.0 * CM
SINGLE = 8.5 * CM
FS = 7  # every annotation; nothing in a figure is smaller
MIN_PT = 7

plt.rcParams.update({
    'font.family': 'Arial',
    'font.size': FS,
    'axes.labelsize': FS,
    'axes.titlesize': FS,
    'xtick.labelsize': FS,
    'ytick.labelsize': FS,
    'legend.fontsize': FS,
    'axes.linewidth': 0.6,
    'xtick.major.width': 0.6,
    'ytick.major.width': 0.6,
    'xtick.major.size': 2.5,
    'ytick.major.size': 2.5,
    'xtick.major.pad': 2,
    'ytick.major.pad': 2,
    'axes.labelpad': 3,
    'axes.spines.top': False,
    'axes.spines.right': False,
    'axes.edgecolor': TXT,
    'text.color': TXT,
    'axes.labelcolor': TXT,
    'xtick.color': TXT,
    'ytick.color': TXT,
    'pdf.fonttype': 42,
    'text.hinting': 'no_hinting',
    'legend.frameon': False,
    'legend.handlelength': 1.4,
    'legend.handletextpad': 0.5,
    'legend.columnspacing': 1.2,
    'legend.borderaxespad': 0.2,
    'errorbar.capsize': 1.6,
})


def load_json(key):
    with open(DATA[key], encoding='utf-8') as fh:
        return json.load(fh)


def load_jsonl(key):
    with open(DATA[key], encoding='utf-8') as fh:
        return [json.loads(line) for line in fh if line.strip()]


def tint(color, f):
    """Mix a colour with white; f = 1 keeps it, f = 0 gives white."""
    r, g, b = to_rgb(color)
    return (1 - f + f * r, 1 - f + f * g, 1 - f + f * b)


def axes_cm(fig, left, bottom, width, height):
    """Axes placed in centimetres from the figure's lower left corner."""
    w, h = fig.get_figwidth() / CM, fig.get_figheight() / CM
    return fig.add_axes([left / w, bottom / h, width / w, height / h])


def letter(ax, s, dx=-0.30, dy=0.06):
    """Bold panel letter at the axes' top left, offset in inches."""
    fig = ax.figure
    ax.text(0, 1, s, transform=ax.transAxes + ScaledTranslation(dx, dy, fig.dpi_scale_trans),
            fontsize=8, fontweight='bold', ha='left', va='bottom')


def save(fig, name):
    problems = layout_problems(fig)
    fig.savefig(HERE / f'fig_{name}.pdf', metadata={'Creator': None, 'Producer': None, 'CreationDate': None})
    fig.savefig(HERE / f'fig_{name}.png', dpi=200, metadata={'Software': None})
    plt.close(fig)
    print(f'fig_{name}: ' + ('; '.join(problems) if problems else 'no overlaps, crossings, clipping or small text'))


def _excluded_lines(fig):
    """Tick marks and legend handles sit beside their text by construction."""
    skip = set()
    legends = list(fig.legends) + [ax.get_legend() for ax in fig.axes if ax.get_legend() is not None]
    for lg in legends:
        skip.update(id(a) for a in lg.findobj())
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for t in axis.get_major_ticks() + axis.get_minor_ticks():
                skip.update((id(t.tick1line), id(t.tick2line)))
    return skip


def _sample(xy, step=0.7):
    """Points every `step` display pixels along a polyline."""
    out = []
    for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:]):
        if not np.all(np.isfinite([x0, y0, x1, y1])):
            continue
        n = max(2, int(np.hypot(x1 - x0, y1 - y0) / step) + 1)
        t = np.linspace(0, 1, n)
        out.append(np.column_stack([x0 + t * (x1 - x0), y0 + t * (y1 - y0)]))
    return out


def _line_points(fig):
    """Display-space points of every drawn line, error bar, cap and marker, each with a radius."""
    skip = _excluded_lines(fig)
    pts = []
    for ln in fig.findobj(Line2D):
        if id(ln) in skip or not ln.get_visible() or ln.axes is None:
            continue
        xy = ln.get_transform().transform(np.asarray(ln.get_xydata(), float))
        bb = ln.axes.bbox
        if ln.get_linestyle() not in ('None', '', ' ', 'none'):
            for seg in _sample(xy):
                pts.append((seg, ln.get_linewidth() / 2 * fig.dpi / 72))
        if ln.get_marker() not in (None, 'None', '', ' ', 'none'):
            keep = xy[(xy[:, 0] >= bb.x0 - 3) & (xy[:, 0] <= bb.x1 + 3)]
            pts.append((keep, ln.get_markersize() / 2 * fig.dpi / 72))
    for lc in fig.findobj(LineCollection):
        if id(lc) in skip or not lc.get_visible():
            continue
        tr = lc.get_transform()
        lw = (lc.get_linewidths() or [0.8])[0]
        for seg in lc.get_segments():
            for s in _sample(tr.transform(np.asarray(seg, float))):
                pts.append((s, lw / 2 * fig.dpi / 72))
    return pts


def layout_problems(fig):
    """Flag overlapping texts, texts that leave the canvas, fonts below 7 pt and texts that a
    drawn line, error bar, cap or marker runs through."""
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    texts = []
    for t in fig.findobj(matplotlib.text.Text):
        if not t.get_visible() or not t.get_text().strip():
            continue
        bb = t.get_window_extent(r)
        if bb.width == 0:
            continue
        texts.append((t, bb))
    out = []
    small = sorted({t.get_fontsize() for t, _ in texts if t.get_fontsize() < MIN_PT})
    if small:
        out.append(f'font below {MIN_PT} pt: {small}')
    for t, bb in texts:
        if bb.x0 < -0.5 or bb.y0 < -0.5 or bb.x1 > W + 0.5 or bb.y1 > H + 0.5:
            out.append(f'clipped: {t.get_text()[:40]!r}')
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            a, b = texts[i][1], texts[j][1]
            ox = min(a.x1, b.x1) - max(a.x0, b.x0)
            oy = min(a.y1, b.y1) - max(a.y0, b.y0)
            if ox > 1.0 and oy > 1.0:
                out.append(f'overlap: {texts[i][0].get_text()[:30]!r} / {texts[j][0].get_text()[:30]!r}')
    pts = _line_points(fig)
    for t, bb in texts:
        x0, x1, y0, y1 = bb.x0 + 0.5, bb.x1 - 0.5, bb.y0 + 1.0, bb.y1 - 1.0  # glyph box, less the leading
        for xy, rad in pts:
            if len(xy) == 0:
                continue
            inside = ((xy[:, 0] > x0 - rad) & (xy[:, 0] < x1 + rad) & (xy[:, 1] > y0 - rad) & (xy[:, 1] < y1 + rad))
            if inside.any():
                out.append(f'line through text: {t.get_text()[:30]!r}')
                break
    return out


def pct(x):
    return None if x is None else 100.0 * x


# ----------------------------------------------------------------------------- data

T2S = load_json('t2_summary')
T2R = load_jsonl('t2_results')
T2F = load_jsonl('t2_fixtures')
T2M = load_jsonl('t2_case_mix')
T1S = load_json('t1_summary')
CAL = load_json('cal2_selection')

O2 = T2S['outcomes']
O1 = T1S['outcomes']


def pol(o, stratum, p):
    return o[stratum]['policies'][p]


def pair(o, stratum, name):
    return o[stratum]['paired'][name]


def disposition_counts(rows, policy):
    """Catch / HOLD on another claim / ABSTAIN / RELEASE for one policy over report rows. Sealed rows
    keep the catch under 'outcomes'; post hoc rows keep it beside the disposition."""
    c = Counter()
    for r in rows:
        d = r['policies'][policy]['disposition']
        if d == 'HOLD':
            caught = r['outcomes'][policy]['catch'] if 'outcomes' in r else r['policies'][policy]['catch']
            c['catch' if caught else 'other_hold'] += 1
        else:
            c[d] += 1
    return c


def check_counts():
    """The sealed summary and the per-report records must agree on every count drawn."""
    by_class = {k: [r for r in T2R if r['class'] == k] for k in ('covered', 'uncovered', 'clean')}
    assert len(T2R) == 288 and all(len(v) == 96 for v in by_class.values())
    assert all(r['schedule'] == 'primary' and r['trial'] == 1 for r in T2R)
    for k, rows in by_class.items():
        for p in ('S', 'C', 'R'):
            q = pol(O2, k, p)
            c = disposition_counts(rows, p)
            assert q['disposition'].get('HOLD', 0) == c['catch'] + c['other_hold'], (k, p)
            assert q['disposition'].get('ABSTAIN', 0) == c['ABSTAIN'], (k, p)
            assert q['disposition'].get('RELEASE', 0) == c['RELEASE'], (k, p)
            if k != 'clean':
                assert q['catch']['count'] == c['catch'], (k, p)
            else:
                assert q['false_hold']['count'] == c['other_hold'], (k, p)
    faulty = [r for r in T2R if r['class'] != 'clean']
    for p in ('S', 'C', 'R', 'Astra', 'Terra'):
        assert pol(O2, 'all', p)['catch']['count'] == sum(r['outcomes'][p]['catch'] for r in faulty), p
    receipts = Counter((r['class'], r['receipt']['status']) for r in T2R)
    assert receipts == Counter({('covered', 'discrepancy'): 96, ('uncovered', 'match'): 96, ('clean', 'match'): 96})
    signs = Counter((x['R minus C']['covered_minus_uncovered'] > 0) - (x['R minus C']['covered_minus_uncovered'] < 0)
                    for x in T2F)
    fs = T2S['mechanism']['fixture_difference_signs']
    assert (signs[1], signs[-1], signs[0]) == (fs['positive'], fs['negative'], fs['zero'])
    assert len(T2F) == T2S['mechanism']['paired_fixture_count'] == 96
    return by_class, faulty


BY_CLASS, FAULTY = check_counts()

PH = load_jsonl('posthoc_records')
PHS = load_json('posthoc_summary')


def check_posthoc():
    """The post hoc records must repeat the sealed S, C and R decisions report by report, and their
    own counts must match the revision's summary, before the two receipt comparators are drawn."""
    assert PHS['post_hoc'] and PHS['revision_execution'] == {'new_model_calls': 0, 'new_numerical_solves': 0}
    sealed = {r['id']: r for r in T2R}
    assert len(PH) == 288 and {r['id'] for r in PH} == set(sealed)
    for r in PH:
        s = sealed[r['id']]
        assert r['class'] == s['class'] and r['receipt_status'] == s['receipt']['status']
        for p in ('S', 'C', 'R'):
            assert r['policies'][p]['disposition'] == s['policies'][p]['disposition'], (r['id'], p)
            assert r['policies'][p]['catch'] == s['outcomes'][p]['catch'], (r['id'], p)
    by_class = {k: [r for r in PH if r['class'] == k] for k in ('covered', 'uncovered', 'clean')}
    out = PHS['outcomes']
    for k, rows in by_class.items():
        for name, key in POSTHOC_KEY.items():
            c = Counter()
            for r in rows:
                pr = r['policies'][key]
                c['catch' if pr['catch'] else ('other_hold' if pr['disposition'] == 'HOLD' else pr['disposition'])] += 1
            if k != 'clean':
                q = out[k]['policies'][key]
                disp = Counter(q['dispositions'])
                assert q['catch']['count'] == c['catch'], (k, name)
            else:  # the summary has no clean stratum: all reports minus the two fault strata
                disp = (Counter(out['all']['policies'][key]['dispositions'])
                        - Counter(out['covered']['policies'][key]['dispositions'])
                        - Counter(out['uncovered']['policies'][key]['dispositions']))
                assert out['all']['policies'][key]['false_hold']['count'] == c['other_hold'], (k, name)
            assert disp.get('HOLD', 0) == c['catch'] + c['other_hold'], (k, name)
            assert disp.get('ABSTAIN', 0) == c['ABSTAIN'], (k, name)
            assert disp.get('RELEASE', 0) == c['RELEASE'], (k, name)
    return by_class


PH_BY_CLASS = check_posthoc()


def check_false_release_contrasts():
    """The revision's unchecked-stratum false-release contrasts must equal the sealed paired
    transitions, and its per-report inputs must repeat the sealed dispositions."""
    m = load_json('b11_summary')['B11']['metrics']
    for other in ('S', 'C'):
        q = pair(O2, 'uncovered', f'R minus {other}')['faulty_release_transitions']
        assert abs(100 * q['difference'] - m[f'R minus {other} false-release difference (percentage points)']) < 1e-9
        assert abs(100 * q['difference_interval']['low'] - m[f'R minus {other} paired 95% lower limit (percentage points)']) < 1e-9
        assert abs(100 * q['difference_interval']['high'] - m[f'R minus {other} paired 95% upper limit (percentage points)']) < 1e-9
        assert q['difference_interval']['draws'] == m['bootstrap draws'] == 10000
        assert (q['new'], q['removed']) == (m[f'R-only releases versus {other}'], m[f'{other}-only releases versus R'])
    sealed = {r['id']: r for r in T2R}
    recs = load_jsonl('b11_records')
    assert len(recs) == 96 and {r['id'] for r in recs} == {r['id'] for r in BY_CLASS['uncovered']}
    for r in recs:
        for p in ('S', 'C', 'R'):
            assert r['false_release'][p] == int(sealed[r['id']]['policies'][p]['disposition'] == 'RELEASE'), r['id']


check_false_release_contrasts()


# ----------------------------------------------------------------------------- figure: coverage contrast

def forest_rows(ax, rows, xlim, count_col=True):
    """Grouped forest plot. rows: ('head', label) or ('row', label, colour key, est, lo, hi, count).
    The zero line is drawn per group, so it never runs through a group heading."""
    y = 0
    ticks, labels, heads, groups = [], [], [], []
    for r in rows:
        if r[0] == 'head':
            y -= 0.35 if heads else 0
            heads.append((y, r[1]))
            groups.append([])
            y -= 0.85
            continue
        _, lab, key, est, lo, hi, cnt = r
        ax.errorbar(est, y, xerr=[[est - lo], [hi - est]], fmt='o', ms=3.4, color=COL[key],
                    elinewidth=0.8, capthick=0.8, zorder=3)
        ticks.append(y)
        labels.append(lab)
        groups[-1].append(y)
        if cnt and count_col:
            ax.text(1.04, y, cnt, transform=ax.get_yaxis_transform(), fontsize=FS, va='center', ha='left')
        y -= 1
    for g in groups:
        ax.plot([0, 0], [g[0] + 0.42, g[-1] - 0.42], color=SUB, lw=0.7, ls=(0, (3, 2)), zorder=1)
    return y, ticks, labels, heads


def fig_coverage_contrast():
    fig = plt.figure(figsize=(FULL, 2.85))
    top, bottom = 0.80, 0.215
    ax_a = fig.add_axes([0.07, bottom, 0.235, top - bottom])
    ax_b = fig.add_axes([0.42, bottom, 0.225, top - bottom])
    ax_c = fig.add_axes([0.825, bottom, 0.16, top - bottom])

    # a: catch rate per faulty report, by stratum, with the standard-fault ceiling.
    strata = [('covered', 'Checked claim'), ('uncovered', 'Unchecked claim')]
    off = {'S': -0.25, 'C': 0.0, 'R': 0.25}
    for gi, (k, _) in enumerate(strata):
        for p in ('S', 'C', 'R'):
            q = pol(O2, k, p)['catch']
            x = gi + off[p]
            y = pct(q['rate'])
            lo, hi = pct(q['interval']['low']), pct(q['interval']['high'])
            ax_a.errorbar(x, y, yerr=[[y - lo], [hi - y]], fmt='o', ms=3.6, color=COL[p], mec=COL[p],
                          elinewidth=0.8, capthick=0.8, zorder=3)
            ax_a.text(x, lo - 3.0, f"{q['count']}", fontsize=FS, color=COL[p], ha='center', va='top')
    t1 = [pol(O1, k, p)['catch'] for k, _ in strata for p in ('S', 'C', 'R')]
    assert all(q['count'] == q['denominator'] == 24 for q in t1)
    ax_a.axhline(100, color=SUB, lw=0.7, ls=(0, (3, 2)), zorder=1)
    ax_a.text(1.0, 96.5, 'Standard tier:\nevery policy\n24/24 in each\nstratum', fontsize=FS, color=SUB,
              ha='center', va='top', linespacing=1.15)
    ax_a.set_xlim(-0.5, 1.5)
    ax_a.set_ylim(0, 112)
    ax_a.set_yticks([0, 25, 50, 75, 100])
    ax_a.set_xticks([0, 1])
    ax_a.set_xticklabels(['Fault on the\nchecked claim', 'Fault on an\nunchecked claim'])
    ax_a.set_ylabel('Verified catches (% of 96 faulty reports)')
    ax_a.text(0.5, 1.03, 'Point labels are counts', transform=ax_a.transAxes, ha='center', va='bottom',
              fontsize=FS, color=SUB)
    ax_a.tick_params(axis='x', length=0)
    letter(ax_a, 'a', dx=-0.42)

    # b: paired differences per 100 faulty reports, and their difference between strata.
    rows = []
    for k, label in (('covered', 'Checked claim'), ('uncovered', 'Unchecked claim')):
        rows.append(('head', label))
        for name, first in (('R minus C', 'R'), ('R minus S', 'R'), ('C minus S', 'C')):
            q = pair(O2, k, name)
            d = q['catch_sensitivity_diff']
            cells = q['cells_faulty']
            rows.append(('row', name.replace(' minus ', ' − '), first, pct(d['rate']),
                         pct(d['interval']['low']), pct(d['interval']['high']),
                         f"{cells['second_only']} vs {cells['first_only']}"))
    rows.append(('head', 'Checked minus unchecked'))
    for name in ('R minus C', 'R minus S'):
        q = T2S['coverage_interactions'][name]
        rows.append(('row', name.replace(' minus ', ' − '), 'R', pct(q['estimate']),
                     pct(q['interval']['low']), pct(q['interval']['high']), None))
    xmin, xmax = -30, 72
    y, ticks, labels, heads = forest_rows(ax_b, rows, (xmin, xmax))
    for yh, lab in heads:
        ax_b.text(xmin + 1, yh, lab, fontsize=FS, fontweight='bold', va='center', ha='left')
    ax_b.set_yticks(ticks)
    ax_b.set_yticklabels(labels)
    ax_b.tick_params(axis='y', length=0)
    ax_b.set_ylim(y + 0.45, 0.5)
    ax_b.set_xlim(xmin, xmax)
    ax_b.set_xticks([-25, 0, 25, 50])
    ax_b.set_xlabel('Paired difference in catches per 100 faulty reports\n(checked minus unchecked: percentage points)')
    ax_b.text(1.04, 1.0, 'Caught only by\nfirst vs second', transform=ax_b.transAxes,
              fontsize=FS, va='bottom', ha='left', color=SUB, linespacing=1.15)
    ax_b.spines['left'].set_visible(False)
    letter(ax_b, 'b', dx=-0.44)

    # c: fixture-level checked-minus-unchecked R - C difference.
    vals = Counter(x['R minus C']['covered_minus_uncovered'] for x in T2F)
    xs = [-2, -1, 0, 1, 2]
    hs = [vals.get(v, 0) for v in xs]
    colors = [COL['R'] if v != 0 else tint(SUB, 0.45) for v in xs]
    bar_w = 0.72
    ax_c.bar(xs, hs, width=bar_w, color=colors, edgecolor='none', zorder=2)
    for v, h in zip(xs, hs):
        ax_c.text(v, h + 1.0, str(h), ha='center', va='bottom', fontsize=FS)
    # Group totals: a bracket over the negative and over the positive bars, each with its fixture count,
    # so the 43 positive, 43 zero and 10 negative fixtures can be read off directly.
    fs = T2S['mechanism']['fixture_difference_signs']
    sides = [('negative', [-2, -1], fs['negative']), ('positive', [1, 2], fs['positive'])]
    assert sum(vals.get(v, 0) for v in (-2, -1)) == fs['negative'] and vals.get(0, 0) == fs['zero']
    assert sum(vals.get(v, 0) for v in (1, 2)) == fs['positive']
    for word, grp, n in sides:
        yb = max(vals.get(v, 0) for v in grp) + 5.6
        x0b, x1b = grp[0] - bar_w / 2, grp[-1] + bar_w / 2
        ax_c.plot([x0b, x0b, x1b, x1b], [yb - 1.2, yb, yb, yb - 1.2], color=SUB, lw=0.6, zorder=3,
                  solid_joinstyle='miter')
        ax_c.text((x0b + x1b) / 2, yb + 0.8, f'{word}\n{n}', ha='center', va='bottom', fontsize=FS, color=SUB,
                  linespacing=1.1)
    ax_c.set_xticks(xs)
    ax_c.set_xticklabels(['−2', '−1', '0', '+1', '+2'])
    ax_c.set_xlim(-2.6, 2.6)
    ax_c.set_ylim(0, 52)
    ax_c.set_yticks([0, 10, 20, 30, 40, 50])
    ax_c.set_ylabel('Fixtures (of 96)')
    ax_c.set_xlabel('R − C, checked minus\nunchecked (catches)')
    letter(ax_c, 'c', dx=-0.33)

    handles = [Line2D([], [], marker='o', ls='', ms=3.6, color=COL[p]) for p in ('S', 'C', 'R')]
    fig.legend(handles, [LONG[p] for p in ('S', 'C', 'R')], loc='upper center', ncol=3,
               bbox_to_anchor=(0.5, 1.0))
    save(fig, 'coverage_contrast')


# ----------------------------------------------------------------------------- figure: receipt trace

# On a clean report there is no faulty claim, so every HOLD falls in the second class and is a false HOLD.
# ABSTAIN is defined by what the final policy forwards: for C it includes patterns with one valid HOLD vote.
DISP = [('catch', 'HOLD naming the faulty claim (verified catch)', 1.0, None),
        ('other_hold', 'HOLD naming no faulty claim (on a clean report: false HOLD)', 0.42, None),
        ('ABSTAIN', 'ABSTAIN (sent to triage, no claim forwarded)', 0.22, '/////'),
        ('RELEASE', 'RELEASE', 0.0, None)]


def text_width_px(fig, s):
    t = fig.text(0, 0, s, fontsize=FS)
    w = t.get_window_extent(fig.canvas.get_renderer()).width
    t.remove()
    return w


def stacked_row(ax, y, counts, color, height=0.62, total=96):
    """One stacked bar of dispositions. Every non-empty segment carries its count: inside the segment
    when the number fits, otherwise just above the bar over the segment's centre."""
    fig = ax.figure
    fig.canvas.draw()
    x = 0
    for key, _, f, hatch in DISP:
        n = counts.get(key, 0)
        if n == 0:
            continue
        fc = tint(color, f) if f > 0 else 'white'
        ax.barh(y, n, left=x, height=height, color=fc, edgecolor=color, lw=0.6, hatch=hatch, zorder=2)
        seg_px = ax.transData.transform((x + n, y))[0] - ax.transData.transform((x, y))[0]
        if seg_px >= text_width_px(fig, str(n)) + 1.5 * fig.dpi / 72:
            dark = f >= 0.99
            ax.text(x + n / 2, y, str(n), ha='center', va='center', fontsize=FS,
                    color='white' if dark else TXT, zorder=4,
                    bbox=dict(boxstyle='square,pad=0.1', fc='white', ec='none') if hatch else None)
        else:
            ax.annotate(str(n), xy=(x + n / 2, y + height / 2), xytext=(0, -1.0), textcoords='offset points',
                        ha='center', va='bottom', fontsize=FS, color=TXT, zorder=4, annotation_clip=False)
        x += n
    assert x == total


def signed(v, nd=1):
    """Signed number with a true minus sign; zero carries no sign."""
    s = f'{v:+.{nd}f}'
    return s.replace('-', '−') if float(s) != 0 else s.lstrip('+-')


def est_interval(est, lo, hi):
    return f'{signed(est)} [{signed(lo)}, {signed(hi)}]'


def fig_receipt_trace():
    fig = plt.figure(figsize=(FULL, 3.25))
    H = fig.get_figheight() / CM
    bottom, top = 1.45, H - 1.45
    # The gap keeps the end label 96 of one panel clear of the start label 0 of the next.
    left, gap, width = 1.55, 0.5, 3.0
    panels = [('covered', 'Checked-claim faults', 'discrepancy'),
              ('uncovered', 'Unchecked-claim faults', 'match'),
              ('clean', 'Verified clean reports', 'match')]
    # Study policies on top; the two post hoc receipt comparators below a gap, on shared rows.
    order = [('S', 5.6), ('C', 4.6), ('R', 3.6), ('Rule', 1.6), ('Override', 0.6)]
    for i, (k, xlabel, status) in enumerate(panels):
        ax = axes_cm(fig, left + i * (width + gap), bottom, width, top - bottom)
        ax.set_xlim(0, 96)
        ax.set_ylim(0.1, 6.15)
        rows, ph_rows = BY_CLASS[k], PH_BY_CLASS[k]
        assert all(r['receipt']['status'] == status for r in rows)
        for p, y in order:
            if p in POSTHOC_KEY:
                counts = disposition_counts(ph_rows, POSTHOC_KEY[p])
            else:
                counts = disposition_counts(rows, p)
            stacked_row(ax, y, counts, COL[p], height=0.56)
        ax.set_yticks([y for _, y in order])
        ax.set_yticklabels([SHORT[p] for p, _ in order] if i == 0 else [])
        if i == 0:
            for t, (p, _) in zip(ax.get_yticklabels(), order):
                t.set_color(COL[p])
                t.set_fontweight('bold')
            ax.text(-0.025, 2.6, 'post hoc,\nno new\nmodel call', transform=ax.get_yaxis_transform(),
                    fontsize=FS, color=SUB, ha='right', va='center', style='italic', linespacing=1.1)
        ax.axhline(2.6, color=GRID, lw=0.6, ls=(0, (3, 2)), zorder=0)
        ax.tick_params(axis='y', length=0)
        ax.set_xticks([0, 48, 96])
        ax.set_xlabel(f'{xlabel}\n(n = 96)\nevery receipt: {status}')
        ax.spines['left'].set_visible(False)
        letter(ax, 'abc'[i], dx=-0.58 if i == 0 else -0.10, dy=0.04)

    # d: paired false-release differences, R against S and C, in each fault stratum and over all faulty
    # reports, each row with its estimate and interval printed beside it.
    xd, wd = left + 3 * width + 2 * gap + 0.80, 1.25
    ax = axes_cm(fig, xd, bottom, wd, top - bottom)
    rows, est = [], []
    for k, label, n in (('covered', 'Checked claim', 96), ('uncovered', 'Unchecked claim', 96),
                        ('all', 'All faulty reports', 192)):
        rows.append(('head', label))
        for other in ('S', 'C'):
            q = pair(O2, k, f'R minus {other}')['faulty_release_transitions']
            assert q['denominator'] == n and q['difference_interval']['draws'] == 10000
            e, lo, hi = pct(q['difference']), pct(q['difference_interval']['low']), pct(q['difference_interval']['high'])
            rows.append(('row', f'R − {other}', 'R', e, lo, hi, f"{q['new']} vs {q['removed']}"))
            est.append(est_interval(e, lo, hi))
    y, ticks, labels, heads = forest_rows(ax, rows, (-34, 32), count_col=False)
    for yh, lab in heads:
        ax.text(-0.62 / wd, yh, lab, transform=ax.get_yaxis_transform(), fontsize=FS, fontweight='bold',
                va='center', ha='left')
    # Text columns right of the plot: x in figure coordinates, y on the rows' data heights.
    x_est, x_cnt = (xd + wd + 0.10) / 17.0, 16.97 / 17.0
    tr = matplotlib.transforms.blended_transform_factory(fig.transFigure, ax.transData)
    cnts = [r[6] for r in rows if r[0] == 'row']
    for yy, e, cnt in zip(ticks, est, cnts):
        fig.text(x_est, yy, e, transform=tr, fontsize=FS, va='center', ha='left')
        fig.text(x_cnt, yy, cnt, transform=tr, fontsize=FS, va='center', ha='right')
    hy = ax.get_position().y1 + 0.06 / H
    fig.text(x_est, hy, 'Difference\n[95% interval]', fontsize=FS, color=SUB, va='bottom', ha='left',
             linespacing=1.15)
    fig.text(x_cnt, hy, 'Released\nonly by first\nvs second', fontsize=FS, color=SUB, va='bottom', ha='right',
             linespacing=1.15)
    ax.set_yticks(ticks)
    ax.set_yticklabels(labels)
    ax.tick_params(axis='y', length=0)
    ax.set_ylim(y + 0.45, 0.5)
    ax.set_xlim(-34, 32)
    ax.set_xticks([-25, 0, 25])
    ax.set_xlabel('Paired difference in\nfalse releases\n(percentage points)')
    ax.spines['left'].set_visible(False)
    letter(ax, 'd', dx=-0.62 / 2.54, dy=0.04)

    handles = [Patch(facecolor=tint('#3a3a3a', f) if f > 0 else 'white', edgecolor='#3a3a3a', lw=0.6, hatch=h)
               for _, _, f, h in DISP]
    fig.legend(handles, [d[1] for d in DISP], loc='upper left', ncol=2, bbox_to_anchor=(0.003, 1.0),
               handlelength=1.6, handleheight=0.9, columnspacing=1.0, labelspacing=0.35, borderaxespad=0.1)
    save(fig, 'receipt_trace')


# ----------------------------------------------------------------------------- figure: council aggregation

def count_beside(ax, lo, hi, y, text, color, xmin):
    """Count label left of the interval, or right of it when the left side has no room."""
    fig = ax.figure
    w = fig.text(0, 0, text, fontsize=FS).get_window_extent(fig.canvas.get_renderer()).width
    fig.texts.pop()
    x_lo = ax.transData.transform((lo, y))[0] - 3.5 * fig.dpi / 72 - w
    if x_lo > ax.transData.transform((xmin, y))[0] + 1:
        ax.annotate(text, xy=(lo, y), xytext=(-3.5, 0), textcoords='offset points', fontsize=FS, color=color,
                    va='center', ha='right')
    else:
        ax.annotate(text, xy=(hi, y), xytext=(3.5, 0), textcoords='offset points', fontsize=FS, color=color,
                    va='center', ha='left')


def fig_council_aggregation():
    fig = plt.figure(figsize=(FULL, 2.8))
    H = fig.get_figheight() / CM
    bottom, top = 1.25, H - 0.9
    order = ['S', 'Astra', 'Terra', 'C', 'R']
    ylab = {'S': 'S (gpt-6.1-sol)', 'Astra': 'gpt-6-astra alone', 'Terra': 'gpt-6.1-terra alone',
            'C': 'C, council', 'R': 'R, replay-assisted'}
    cols = [('catch', 'Catches\n(% of 192 faulty)', (-4, 100), [0, 50, 100]),
            ('false_release', 'False releases\n(% of 192 faulty)', (0, 72), [0, 30, 60]),
            ('false_hold', 'False HOLDs\n(% of 96 clean)', (0, 32), [0, 10, 20, 30]),
            ('c_minus', 'C minus member\n(per 100 faulty)', (-32, 72), [-25, 0, 25, 50])]
    x0, w, gap = 2.25, 1.63, 0.36
    axes = []
    for m, (key, xl, lim, ticks) in enumerate(cols):
        ax = axes_cm(fig, x0 + m * (w + gap), bottom, w, top - bottom)
        axes.append(ax)
        ax.set_xlim(*lim)
        ax.set_ylim(-len(order) + 0.45, 0.55)
        for j, p in enumerate(order):
            if key == 'c_minus':
                if p not in ('S', 'Astra', 'Terra'):
                    continue
                q = pair(O2, 'all', f'C minus {p}')
                d = q['catch_sensitivity_diff']
                v, lo, hi = pct(d['rate']), pct(d['interval']['low']), pct(d['interval']['high'])
                ax.errorbar(v, -j, xerr=[[v - lo], [hi - v]], fmt='o', ms=3.4, color=COL['C'],
                            elinewidth=0.8, capthick=0.8, zorder=3)
                cells = q['cells_faulty']
                ax.text(1.05, -j, f"{cells['second_only']} vs {cells['first_only']}",
                        transform=ax.get_yaxis_transform(), fontsize=FS, va='center', ha='left')
                continue
            q = pol(O2, 'all', p)[key]
            v, lo, hi = pct(q['rate']), pct(q['interval']['low']), pct(q['interval']['high'])
            ax.errorbar(v, -j, xerr=[[v - lo], [hi - v]], fmt='o', ms=3.4, color=COL[p], elinewidth=0.8,
                        capthick=0.8, zorder=3)
            count_beside(ax, lo, hi, -j, str(q['count']), COL[p], lim[0])
        if key == 'c_minus':
            ax.axvline(0, color=SUB, lw=0.7, ls=(0, (3, 2)), zorder=1)
            ax.text(1.05, 1.0, 'C only vs\nmember only', transform=ax.transAxes, fontsize=FS,
                    color=SUB, ha='left', va='bottom', linespacing=1.15)
        ax.axhline(-2.5, color=GRID, lw=0.6, zorder=0)
        ax.set_yticks([-j for j in range(len(order))])
        ax.set_yticklabels([ylab[p] for p in order] if m == 0 else [])
        ax.tick_params(axis='y', length=0)
        if m == 0:
            for t, p in zip(ax.get_yticklabels(), order):
                t.set_color(COL[p])
        ax.set_xticks(ticks)
        ax.set_xlabel(xl)
    best = T2S['solo_council_members']['best_observed_members']
    assert best == ['Astra']
    axes[0].axvline(pct(pol(O2, 'all', 'Astra')['catch']['rate']), color=COL['Astra'], lw=0.6,
                    ls=(0, (2, 2)), zorder=1)
    letter(axes[0], 'a', dx=-0.86, dy=0.03)
    # Whiskers of all four columns, the absolute rates and the paired C - member differences alike.
    draws = {pol(O2, 'all', p)[k]['interval']['draws'] for p in order for k in ('catch', 'false_release')}
    draws |= {pair(O2, 'all', f'C minus {p}')['catch_sensitivity_diff']['interval']['draws']
              for p in ('S', 'Astra', 'Terra')}
    assert draws == {10000} and T2S['outcomes']['all']['fixtures'] == 96
    mid = (axes[0].get_position().x0 + axes[2].get_position().x1) / 2
    fig.text(mid, axes[0].get_position().y1 + 0.12 / H,
             'Point labels are counts. Whiskers in all four columns are 95%\n'
             'intervals from 10,000 resamples of whole fixtures (n = 96)',
             ha='center', va='bottom', fontsize=FS, color=SUB, linespacing=1.15)

    # b: what the council did with each faulty report, by which members named the faulty claim.
    groups = [('SA', 'S and\ngpt-6-astra'), ('A', 'gpt-6-astra\nonly'), ('S', 'S only'), ('', 'No member')]
    named = Counter()
    disp = {g: Counter() for g, _ in groups}
    for r in FAULTY:
        who = ''.join(m[0] for m in ('S', 'Astra', 'Terra') if r['outcomes'][m]['catch'])
        named[who] += 1
        d = r['policies']['C']['disposition']
        disp[who]['catch' if r['outcomes']['C']['catch'] else ('other_hold' if d == 'HOLD' else d)] += 1
    assert sum(r['outcomes']['Terra']['catch'] for r in FAULTY) == 0
    assert set(named) <= {g for g, _ in groups} and sum(named.values()) == 192
    assert sum(c['catch'] for c in disp.values()) == pol(O2, 'all', 'C')['catch']['count']
    omitted = T2S['council_agreement']['all']['added_consequential_not_forwarded']['count']
    assert disp['A']['ABSTAIN'] + disp['A']['RELEASE'] == omitted
    xb = 14.0
    ax = axes_cm(fig, xb, bottom, 16.95 - xb, top - bottom)
    ax.set_ylim(-len(groups) + 0.5, 0.5)
    ax.set_xlim(0, 70)
    bar_h = 0.56
    for j, (g, lab) in enumerate(groups):
        stacked_row(ax, -j, disp[g], COL['C'], height=bar_h, total=named[g])
    # The leading member's diagnoses that the vote did not forward: the ABSTAIN and RELEASE segments of the
    # row where only gpt-6-astra named the faulty claim, bracketed and counted against that row's total.
    ja = [g for g, _ in groups].index('A')
    x0b, x1b = disp['A']['catch'], disp['A']['catch'] + omitted
    assert disp['A']['other_hold'] == 0 and x1b == named['A']
    yb = -ja + bar_h / 2 + 0.07
    ax.plot([x0b, x0b, x1b, x1b], [yb - 0.05, yb, yb, yb - 0.05], color=TXT, lw=0.6, zorder=3,
            solid_joinstyle='miter')
    ax.text((x0b + x1b) / 2, yb + 0.03, f"{omitted} of {named['A']} not forwarded", fontsize=FS, ha='center',
            va='bottom', color=TXT)
    ax.set_yticks([-j for j in range(len(groups))])
    ax.set_yticklabels([f'{lab} ({named[g]})' for g, lab in groups])
    ax.tick_params(axis='y', length=0)
    ax.set_xticks([0, 20, 40, 60])
    ax.set_xlabel('Faulty reports,\nby C disposition')
    ax.set_ylabel('Members that named the faulty claim', color=SUB)
    ax.spines['left'].set_visible(False)
    letter(ax, 'b', dx=-(xb - 11.6) / 2.54, dy=0.03)
    handles = [Patch(facecolor=tint(COL['C'], f) if f > 0 else 'white', edgecolor=COL['C'], lw=0.6, hatch=h)
               for _, _, f, h in DISP]
    names = ['C catch', 'C HOLD, other claim', 'C ABSTAIN', 'C RELEASE']
    fig.legend(handles, names, loc='upper right', ncol=2, bbox_to_anchor=(0.997, 1.0), handlelength=1.3,
               handleheight=0.8, columnspacing=0.9, labelspacing=0.3, borderaxespad=0.1)
    save(fig, 'council_aggregation')


# ----------------------------------------------------------------------------- figure: effort and yield

def fig_effort_yield():
    fig = plt.figure(figsize=(FULL, 2.95))
    bottom, top = 0.16, 0.79
    ax = fig.add_axes([0.08, bottom, 0.385, top - bottom])
    bench = T2S['sensitivity_inputs']['primary_upper_benchmark_per_100']
    assert bench == 5
    ax.axhline(0, color=SUB, lw=0.6, zorder=1)
    ax.axvline(0, color=SUB, lw=0.6, zorder=1)
    ax.axhline(bench, color=SUB, lw=0.7, ls=(0, (3, 2)), zorder=1)
    ax.text(47, bench + 0.5, 'interpretation\nbenchmark, 5 per 100', fontsize=FS, color=SUB, va='bottom',
            ha='right', linespacing=1.15)
    # Whole-tier outcomes: each tier's points cover all its screened reports, clean controls included,
    # so they carry the tier's name, not the name of its faults.
    for tier, o, filled in (('hard', O2, True), ('standard', O1, False)):
        assert o['all']['denominators']['screened'] == (288 if tier == 'hard' else 72)
        for p in ('C', 'R'):
            q = pair(o, 'all', f'{p} minus S')
            yl = q['catch_yield_diff']
            wl = q['effort_and_workload_diff']['wall_s']
            yv, ylo, yhi = 100 * yl['rate'], 100 * yl['interval']['low'], 100 * yl['interval']['high']
            xv, xlo, xhi = wl['rate'], wl['interval']['low'], wl['interval']['high']
            ax.errorbar(xv, yv, xerr=[[xv - xlo], [xhi - xv]], yerr=[[yv - ylo], [yhi - yv]], fmt='o', ms=4.2,
                        color=COL[p], mfc=COL[p] if filled else 'white', mec=COL[p], mew=0.9,
                        elinewidth=0.8, capthick=0.8, zorder=4 if filled else 3)
            calls = q['effort_and_workload_diff']['calls']['rate']
            if filled:
                extra = 'no extra calls' if abs(calls) < 1e-9 else f'{calls:+.2f} calls per report'
                if p == 'R':  # above the top cap, clear of both error bars and of the S axis line
                    ax.text(xv, yhi + 0.9, f'{SHORT[p]}, hard tier\n{extra}', fontsize=FS, color=COL[p],
                            ha='center', va='bottom', linespacing=1.15)
                else:
                    ax.text(xlo - 1.5, yv - 2.4, f'{SHORT[p]}, hard tier\n{extra}', fontsize=FS, color=COL[p],
                            ha='right', va='center', linespacing=1.15)
            else:
                z = q['zero_event_upper_per_100_screened']
                assert q['cells_faulty']['second_only'] == 0 and z is not None
                ax.plot([xv, xv], [0, z], color=COL[p], lw=0.8, ls=(0, (1, 1.2)), zorder=2)
                ax.plot([xv - 1.0, xv + 1.0], [z, z], color=COL[p], lw=0.8, zorder=2)
                ax.text(xv + (-1.6 if p == 'R' else 0), -1.1, f'{SHORT[p]}, standard tier', fontsize=FS,
                        color=COL[p], ha='right' if p == 'R' else 'center', va='top')
    ax.plot([0], [0], marker='s', ms=4.2, color=COL['S'], zorder=5)
    ax.text(1.2, -1.1, 'S', fontsize=FS, color=COL['S'], fontweight='bold', va='top')
    ax.set_xlim(-28, 48)
    ax.set_ylim(-7.5, 21)
    ax.set_yticks([-5, 0, 5, 10, 15, 20])
    ax.set_xlabel('Incremental sequential automated review time vs S (s per report)', labelpad=4)
    ax.set_ylabel('Net additional catches vs S\n(per 100 screened reports)')
    letter(ax, 'a', dx=-0.52)

    # b: frozen case mixes - net catch yield versus the share of faults on the checked claim.
    ax = fig.add_axes([0.58, bottom, 0.305, top - bottom])
    ax.axhline(0, color=SUB, lw=0.6, zorder=1)
    prevs = sorted({m['prevalence'] for m in T2M})
    shares = sorted({m['covered_share_of_faults'] for m in T2M})
    assert len(T2M) == 25 and len(prevs) == 5 and len(shares) == 5
    design = T2S['design_mix']
    for p_name, dxo in (('C', -0.012), ('R', 0.012)):
        for prev in prevs:
            ms = sorted((m for m in T2M if m['prevalence'] == prev), key=lambda m: m['covered_share_of_faults'])
            xs = [m['covered_share_of_faults'] for m in ms]
            ys = [100 * m['upgrades'][p_name]['per_report_diff']['catch'] for m in ms]
            if abs(prev - design['prevalence']) < 1e-9:
                lo = [100 * m['upgrades'][p_name]['intervals']['catch']['low'] for m in ms]
                hi = [100 * m['upgrades'][p_name]['intervals']['catch']['high'] for m in ms]
                ax.errorbar([x + dxo for x in xs], ys,
                            yerr=[[y - l for y, l in zip(ys, lo)], [h - y for y, h in zip(ys, hi)]],
                            fmt='o-', ms=3.4, lw=1.0, color=COL[p_name], elinewidth=0.8, capthick=0.8, zorder=4)
            else:
                ax.plot(xs, ys, '-', lw=0.6, color=tint(COL[p_name], 0.5), zorder=2)
    # Fault prevalence p of every line, for both upgrades: a label column right of the panel, R labels
    # above the split and C labels below it, each joined by a thin leader to its line's end at r = 1.
    # Labels keep the lines' order and are spread only as far as they must be not to collide.
    frac = {0.05: '1/20', 0.1: '1/10', 0.25: '1/4', 0.5: '1/2'}
    ends = {}
    for p_name in ('C', 'R'):
        for prev in prevs:
            m = [m for m in T2M if m['prevalence'] == prev and m['covered_share_of_faults'] == 1.0][0]
            ends[p_name, prev] = 100 * m['upgrades'][p_name]['per_report_diff']['catch']
    assert max(ends['C', p] for p in prevs) < 0 < min(ends['R', p] for p in prevs)
    step = 2.9  # label pitch in data units (about 0.32 cm)
    split = (max(ends['C', p] for p in prevs) + min(ends['R', p] for p in prevs)) / 2
    lab_y = {}
    y = split + step / 2
    for prev in sorted(prevs, key=lambda p: ends['R', p]):
        y = max(ends['R', prev], y)
        lab_y['R', prev] = y
        y += step
    y = split - step / 2
    for prev in sorted(prevs, key=lambda p: -ends['C', p]):
        y = min(ends['C', prev], y)
        lab_y['C', prev] = y
        y -= step
    x_lead0, x_lab = 1.035, 1.16
    for (p_name, prev), yl in lab_y.items():
        ax.plot([x_lead0, x_lab - 0.02], [ends[p_name, prev], yl], color=tint(COL[p_name], 0.6), lw=0.5,
                zorder=2, clip_on=False)
        ax.text(x_lab, yl, f"p = {frac.get(round(prev, 4), '2/3')}", fontsize=FS, color=COL[p_name],
                va='center', ha='left')
    # The vertical line is the checked share observed in the study (r = 1/2); the markers and intervals
    # are the estimates at the study's fault prevalence (p = 2/3) across the assumed checked shares.
    r_obs = design['covered_fraction_of_faults']
    ax.plot([r_obs, r_obs], [-14, 20.5], color=SUB, lw=0.6, ls=(0, (1, 1.5)), zorder=1)  # ends below the key
    ax.text(r_obs - 0.02, -13.4, 'observed\nchecked share', fontsize=FS, color=SUB, va='bottom', ha='right',
            linespacing=1.15)
    # Keys in both colours: the study prevalence (markers and intervals) and the other prevalences.
    key_eb = tuple(Line2D([], [], marker='o', ms=3.4, lw=1.0, color=COL[p]) for p in ('R', 'C'))
    key_ln = tuple(Line2D([], [], lw=0.6, color=tint(COL[p], 0.5)) for p in ('R', 'C'))
    ax.legend([key_eb, key_ln], [f"study prevalence, p = {frac.get(round(design['prevalence'], 4), '2/3')}",
                                 'other assumed prevalences p'],
              loc='upper left', bbox_to_anchor=(0.0, 1.03), handlelength=2.6, labelspacing=0.35,
              handler_map={tuple: HandlerTuple(ndivide=None, pad=0.4)})
    ax.set_xlim(-0.04, 1.04)
    ax.set_ylim(-14, 29)
    ax.set_xticks(shares)
    ax.set_xticklabels(['0', '1/4', '1/2', '3/4', '1'])
    ax.set_xlabel('Assumed share of faults on the checked claim, r')
    ax.set_ylabel('Net additional catches vs S\n(per 100 screened reports)')
    letter(ax, 'b', dx=-0.52)

    handles = [Line2D([], [], marker='o', ls='', ms=4.2, color=COL['C']),
               Line2D([], [], marker='o', ls='', ms=4.2, color=COL['R']),
               Line2D([], [], marker='s', ls='', ms=4.2, color=COL['S']),
               Line2D([], [], marker='o', ls='', ms=4.2, color=SUB),
               Line2D([], [], marker='o', ls='', ms=4.2, color=SUB, mfc='white', mew=0.9),
               Line2D([], [], color=SUB, lw=0.8, ls=(0, (1, 1.2)))]
    n2, n1 = O2['all']['denominators']['screened'], O1['all']['denominators']['screened']
    labels = [LONG['C'], LONG['R'], LONG['S'], f'hard tier, all {n2} reports (filled)',
              f'standard tier, all {n1} reports (open)', 'zero-event upper bound, standard tier']
    fig.legend(handles, labels, loc='upper center', ncol=3, bbox_to_anchor=(0.5, 1.0), labelspacing=0.3,
               columnspacing=1.0)
    save(fig, 'effort_yield')


# ----------------------------------------------------------------------------- supplementary figures

def fig_si_calibration():
    fig = plt.figure(figsize=(SINGLE, 2.65))
    ax = fig.add_axes([0.165, 0.185, 0.815, 0.785])
    rec = CAL['records']
    assert CAL['selected'] == ['near_threshold'] and CAL['scheduled'] == CAL['attempted'] == CAL['valid'] == 24
    lo_n, hi_n, n = 4, 8, 12
    # The selection rule applies to the two development columns only; the held-out column shares the
    # catch-rate axis but no selection overlay.
    x0, x1 = -0.45, 1.5
    ax.fill_between([x0, x1], 100 * lo_n / n, 100 * hi_n / n, color=tint(SUB, 0.15), zorder=0, lw=0)
    ax.text(-0.42, 100 * hi_n / n - 1.5, 'selection window,\n4–8 of 12', fontsize=FS, color=SUB, ha='left',
            va='top', linespacing=1.15)
    ax.plot([x0, x1], [90, 90], color=SUB, lw=0.7, ls=(0, (3, 2)), zorder=1)
    ax.text(x1 - 0.03, 91.2, 'upper-limit criterion, 90%', fontsize=FS, color=SUB, ha='right', va='bottom')
    ax.axvline(x1, color=GRID, lw=0.6, zorder=0)
    items = [('propagated_load_factor', 'Propagated\nload-factor\nerror'),
             ('near_threshold', 'Near-threshold\nextraction\nerror')]
    for i, (key, _) in enumerate(items):
        r = rec[key]
        assert r['valid'] == r['denominator'] == n
        v = 100 * r['catches'] / r['denominator']
        ul = 100 * r['one_sided_exact_95_upper']
        ax.plot([i, i], [v, ul], color=COL['S'], lw=0.9, zorder=2)
        ax.plot([i - 0.06, i + 0.06], [ul, ul], color=COL['S'], lw=0.9, zorder=2)
        ax.plot(i, v, 'o', ms=4.2, color=COL['S'], mfc=COL['S'] if r['selected'] else 'white', mew=0.9, zorder=3)
        ax.text(i + 0.1, v, f"{r['catches']}/{n}", fontsize=FS, va='center', ha='left')
    q = pol(O2, 'all', 'S')['catch']
    v, lo, hi = pct(q['rate']), pct(q['interval']['low']), pct(q['interval']['high'])
    ax.errorbar(2, v, yerr=[[v - lo], [hi - v]], fmt='D', ms=3.6, color=COL['S'], elinewidth=0.8, capthick=0.8,
                zorder=3)
    ax.text(2.1, v, f"{q['count']}/{q['denominator']}", fontsize=FS, va='center', ha='left')
    ax.set_xticks([0, 1, 2])
    ax.set_xticklabels([lab for _, lab in items] + ['Near-threshold,\nheld-out'])
    ax.tick_params(axis='x', length=0)
    ax.set_xlim(-0.45, 2.5)
    ax.set_ylim(0, 106)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_ylabel('S verified catches (% of faulty reports)')
    handles = [Line2D([], [], marker='o', ls='', ms=4.2, color=COL['S'], mfc='white', mew=0.9),
               Line2D([], [], marker='o', ls='', ms=4.2, color=COL['S']),
               Line2D([], [], marker='D', ls='', ms=3.6, color=COL['S'])]
    ax.legend(handles, ['development, not selected', 'development, selected', 'held-out first trials'],
              loc='lower left', bbox_to_anchor=(0.0, 0.0), handletextpad=0.3, labelspacing=0.3)
    save(fig, 'si_calibration')


_T1_ROWS = None


def t1_rows(schedule='primary', trial=1):
    global _T1_ROWS
    if _T1_ROWS is None:
        with open(T1 / 'results.jsonl', encoding='utf-8') as fh:
            _T1_ROWS = [json.loads(line) for line in fh if line.strip()]
    return [r for r in _T1_ROWS if r.get('schedule') == schedule and r.get('trial') == trial]


def fig_si_standard_faults():
    # Kept short so that the figure and its caption fit below the standard-fault text on the same page.
    fig = plt.figure(figsize=(FULL, 2.2))
    H = fig.get_figheight() / CM
    bottom, top = 1.3, H - 0.92
    order = ['S', 'Astra', 'Terra', 'C', 'R']
    ylab = {'S': 'S (gpt-6.1-sol)', 'Astra': 'gpt-6-astra alone', 'Terra': 'gpt-6.1-terra alone',
            'C': 'C, council', 'R': 'R, replay-assisted'}
    prim = t1_rows()
    assert len(prim) == 72

    # a: primary catches by stratum and false HOLDs on clean reports (counts from the per-report records,
    # checked against the sealed summary wherever it states them).
    specs = [('covered', 'catch', 'Checked-claim\ncatches (% of 24)'),
             ('uncovered', 'catch', 'Unchecked-claim\ncatches (% of 24)'),
             ('clean', 'false_hold', 'False HOLDs\n(% of 24 clean)')]
    # The wide gap keeps the end label 100 of one mini-axis clear of the start label 0 of the next.
    x0, w, gap = 2.3, 1.45, 0.8
    # Only the false-HOLD rates have non-degenerate intervals; the note names their level and resampling.
    boot = T1S['bootstrap']
    assert boot['draws'] == 10000 and boot['unit'] == 'fixture, resampled within family'
    assert O1['all']['fixtures'] == 24
    fig.text((x0 + (x0 + 3 * w + 2 * gap)) / 2 / 17.0, (top + 0.12) / H,
             'Whiskers: 95% intervals from 10,000 resamples of\n'
             f"whole fixtures within structural family (n = {O1['all']['fixtures']})",
             ha='center', va='bottom', fontsize=FS, color=SUB, linespacing=1.15)
    for m, (k, key, xl) in enumerate(specs):
        ax = axes_cm(fig, x0 + m * (w + gap), bottom, w, top - bottom)
        rows = [r for r in prim if r['class'] == k]
        assert len(rows) == 24
        for j, p in enumerate(order):
            cnt = sum(r['outcomes'][p][key] for r in rows)
            src = O1[k]['policies'].get(p)
            if src is not None:
                assert src[key]['count'] == cnt
            iv = None
            if key == 'false_hold':
                q = pol(O1, 'all', p)['false_hold']
                assert q['count'] == cnt and q['denominator'] == 24 and q['interval']['draws'] == 10000
                iv = q['interval']
            v = 100 * cnt / 24
            if iv and iv.get('low') is not None and iv['high'] > iv['low']:
                lo, hi = pct(iv['low']), pct(iv['high'])
                ax.errorbar(v, -j, xerr=[[v - lo], [hi - v]], fmt='o', ms=3.4, color=COL[p], elinewidth=0.8,
                            capthick=0.8, zorder=3)
            else:
                hi = v
                ax.plot(v, -j, 'o', ms=3.4, color=COL[p], zorder=3, clip_on=False)
            if key == 'false_hold':
                ax.annotate(f'{cnt}/24', xy=(hi, -j), xytext=(3.5, 0), textcoords='offset points', fontsize=FS,
                            color=COL[p], va='center', ha='left')
            else:
                ax.annotate(f'{cnt}/24', xy=(v, -j), xytext=(-4, 0), textcoords='offset points', fontsize=FS,
                            color=COL[p], va='center', ha='right')
        ax.set_ylim(-len(order) + 0.45, 0.55)
        ax.set_yticks([-j for j in range(len(order))])
        ax.set_yticklabels([ylab[p] for p in order] if m == 0 else [])
        if m == 0:
            for t, p in zip(ax.get_yticklabels(), order):
                t.set_color(COL[p])
        ax.tick_params(axis='y', length=0)
        ax.set_xlim((0, 104) if key == 'catch' else (0, 45))
        ax.set_xticks([0, 50, 100] if key == 'catch' else [0, 20, 40])
        ax.set_xlabel(xl)
        if m == 0:
            letter(ax, 'a', dx=-0.88, dy=0.02)

    # b: repeat block, disposition and catch agreement between first and second trials.
    rep = T1S['repeat']
    assert rep['measured'] and rep['reports'] == 12 and len(t1_rows('primary', 2)) == 12
    ax = axes_cm(fig, 9.35, bottom, 2.45, top - bottom)
    pols = ['S', 'C', 'R']
    for j, p in enumerate(pols):
        for k, (key, mk) in enumerate((('disposition_agreement', 'o'), ('catch_agreement', 's'))):
            q = rep['policies'][p][key]
            yy = -j + (0.17 if k == 0 else -0.17)
            ax.plot(100 * q['rate'], yy, mk, ms=3.4, color=COL[p], mfc=COL[p] if k == 0 else 'white', mew=0.9,
                    zorder=3, clip_on=False)
            ax.annotate(f"{q['count']}/{q['denominator']}", xy=(100 * q['rate'], yy), xytext=(-4, 0),
                        textcoords='offset points', fontsize=FS, va='center', ha='right', color=COL[p])
    ax.set_yticks([0, -1, -2])
    ax.set_yticklabels(pols)
    for t, p in zip(ax.get_yticklabels(), pols):
        t.set_color(COL[p])
        t.set_fontweight('bold')
    ax.tick_params(axis='y', length=0)
    ax.set_ylim(-2.6, 0.6)
    ax.set_xlim(0, 104)
    ax.set_xticks([0, 50, 100])
    ax.set_xlabel('Repeat agreement\n(% of 12 report trials)')
    fig.legend([Line2D([], [], marker='o', ls='', ms=3.4, color=SUB),
                Line2D([], [], marker='s', ls='', ms=3.4, color=SUB, mfc='white', mew=0.9)],
               ['disposition', 'catch'], loc='upper left', ncol=2, bbox_to_anchor=(8.45 / 17.0, 1.0),
               handletextpad=0.3, columnspacing=0.8, borderaxespad=0.1)
    letter(ax, 'b', dx=-0.27, dy=0.02)

    # c: unedited producer reports, all screen-eligible and all verified clean.
    un = T1S['unedited']
    uo = un['outcomes']
    assert un['measured'] and un['screen_eligible']['count'] == 24
    assert uo['denominators'] == {'screened': 24, 'faulty': 0, 'clean': 24}
    ax = axes_cm(fig, 12.85, bottom, 3.85, top - bottom)
    for j, p in enumerate(pols):
        q = uo['policies'][p]
        fh, ab = q['false_hold']['count'], q['abstain']['count']
        x = 0
        for n_, f, h in ((fh, 0.42, None), (ab, 0.22, '/////'), (24 - fh - ab, 0.0, None)):
            if n_:
                ax.barh(-j, n_, left=x, height=0.55, color=tint(COL[p], f) if f else 'white', edgecolor=COL[p],
                        lw=0.6, hatch=h, zorder=2)
                ax.text(x + n_ / 2, -j, str(n_), fontsize=FS, ha='center', va='center', color=TXT, zorder=4,
                        bbox=dict(boxstyle='square,pad=0.1', fc='white', ec='none') if h else None)
            x += n_
    ax.set_yticks([0, -1, -2])
    ax.set_yticklabels(pols)
    for t, p in zip(ax.get_yticklabels(), pols):
        t.set_color(COL[p])
        t.set_fontweight('bold')
    ax.tick_params(axis='y', length=0)
    ax.set_ylim(-2.6, 0.6)
    ax.set_xlim(0, 24)
    ax.set_xticks([0, 12, 24])
    ax.set_xlabel('Unedited producer reports\n(24 eligible, all verified clean)')
    ax.spines['left'].set_visible(False)
    handles = [Patch(facecolor=tint('#3a3a3a', f) if f else 'white', edgecolor='#3a3a3a', lw=0.6, hatch=h)
               for f, h in ((0.42, None), (0.22, '/////'), (0.0, None))]
    fig.legend(handles, ['false HOLD', 'ABSTAIN', 'RELEASE'], loc='upper right', ncol=3,
               bbox_to_anchor=(0.997, 1.0), handlelength=1.3, handleheight=0.8, columnspacing=0.8,
               borderaxespad=0.1)
    letter(ax, 'c', dx=-0.27, dy=0.02)
    save(fig, 'si_standard_faults')


def fig_si_effort():
    fig = plt.figure(figsize=(FULL, 2.25))
    H = fig.get_figheight() / CM
    bottom, top = 1.25, H - 0.35
    pols = ['S', 'C', 'R']
    specs = [('wall_s', 'Sequential automated review\ntime (s per report)', (0, 82), [0, 20, 40, 60, 80], '{:.1f}'),
             ('cpu_s', 'Local CPU time of measured\nprocesses (s per report)', (0, 1.55), [0, 0.5, 1.0, 1.5],
              '{:.2f}'),
             ('calls', 'Attempted model calls\n(per report)', (0, 3.7), [0, 1, 2, 3], '{:.2f}')]
    lefts = [2.35, 7.75, 12.8]
    widths = [4.4, 3.95, 3.0]
    for m, (key, xl, lim, ticks, fmt) in enumerate(specs):
        ax = axes_cm(fig, lefts[m], bottom, widths[m], top - bottom)
        y = 0
        yt, yl = [], []
        for tier, o in (('hard', O2), ('standard', O1)):
            for p in pols:
                q = pol(o, 'all', p)['effort'][key]
                assert q['denominator'] == (288 if tier == 'hard' else 72)
                if key == 'calls' and tier == 'hard':  # attempted calls, cut-off attempts included
                    assert q['count'] == sum(r['cost'][p]['calls'] for r in T2R)
                v = q['rate']
                iv = q.get('interval') or {}
                lo, hi = iv.get('low', v), iv.get('high', v)
                ax.barh(y, v, height=0.62, color=tint(COL[p], 1.0 if tier == 'hard' else 0.4), edgecolor='none',
                        zorder=2)
                if hi > lo:
                    ax.errorbar(v, y, xerr=[[v - lo], [hi - v]], fmt='none', ecolor=TXT, elinewidth=0.7,
                                capthick=0.7, zorder=3)
                ax.annotate(fmt.format(v), xy=(max(v, hi), y), xytext=(3.0, 0), textcoords='offset points',
                            fontsize=FS, va='center', ha='left')
                yt.append(y)
                yl.append((p, f'{p}, {tier} tier'))  # per report over the whole tier, clean controls included
                y -= 1
            y -= 0.5
        ax.set_yticks(yt)
        ax.set_yticklabels([lab for _, lab in yl] if m == 0 else [])
        if m == 0:
            for t, (p, _) in zip(ax.get_yticklabels(), yl):
                t.set_color(COL[p])
        ax.tick_params(axis='y', length=0)
        ax.set_ylim(y + 0.6, 0.6)
        ax.set_xlim(*lim)
        ax.set_xticks(ticks)
        ax.set_xlabel(xl)
        letter(ax, 'abc'[m], dx=-0.88 if m == 0 else -0.12, dy=0.02)
    save(fig, 'si_effort')


if __name__ == '__main__':
    fig_coverage_contrast()
    fig_receipt_trace()
    fig_council_aggregation()
    fig_effort_yield()
    fig_si_calibration()
    fig_si_standard_faults()
    fig_si_effort()
