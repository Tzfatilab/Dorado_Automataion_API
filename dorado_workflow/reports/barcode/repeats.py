"""Barcode TVR composition and positions from source-exported motif evidence."""
from collections import Counter, defaultdict
from itertools import groupby
import re
from html import escape
from dorado_workflow.reports.shared.colors import motif_color


COMPOSITION_POLICY = 'canonical_tsq_tandem_tvr_v1'


def motif_priority_key(priority):
    """Protected exact motifs compete with local tandem TVRs by motif length."""
    tier, size, tandem = priority
    return (2 if tier >= 2 or tandem else 1 if tier > 0 else 0), size, tier


def motif_hit_priority(hit, label):
    """Priority belongs to this occurrence, never every occurrence of its motif."""
    exact = hit.get('matched_sequence') == hit['motif']
    tier = (3 if hit['role'] == 'canonical' and exact else
            2 if hit['role'] == 'tvr' and (hit.get('category') == 'tsq' or label == 'TSQ') else
            1 if hit['role'] == 'tvr' else 0)
    return tier, len(hit['motif']), bool(hit.get('repeat_tandem', False))


def select_whole_tvr_hits(start, end, hits, tsq_pattern='AACCGC'):
    """Prefer canonical/TSQ; only adjacent exact TVR copies can override shorter ones.

    Tandem status is local to an occurrence and requires a full adjacent copy of
    the same motif inside the called interval. Duplicate hits do not make a pair.
    Equal-priority TVRs remain ambiguous; rejected TVRs leave no partial fragment.
    """
    starts = defaultdict(set)
    for hit in hits:
        if (hit['role'] == 'tvr' and hit.get('category') != 'tsq' and hit['motif'] != tsq_pattern
                and start <= hit['start'] < hit['end'] <= end
                and hit['end']-hit['start'] == len(hit['motif'])
                and hit.get('matched_sequence') == hit['motif']):
            starts[hit['motif']].add(hit['start'])
    prepared = []
    for hit in hits:
        copy = dict(hit)
        if hit['role'] == 'tvr' and (hit.get('category') == 'tsq' or hit['motif'] == tsq_pattern):
            copy['category'] = 'tsq'
        size = len(hit['motif']); positions = starts[hit['motif']]
        # Reuse eligibility only within the exact interval that established it.
        cached = hit.get('repeat_tandem_interval') == (start, end)
        copy['repeat_tandem'] = bool(cached and hit.get('repeat_tandem', False) or
            hit['start'] in positions and (hit['start']-size in positions or hit['start']+size in positions))
        copy['repeat_tandem_interval'] = (start, end)
        prepared.append(copy)
    blocked = bytearray(end-start)
    priority = lambda item: motif_priority_key(motif_hit_priority(item[1], 'TSQ' if item[1].get('category') == 'tsq' else ''))
    selected = set()
    for _, bucket in groupby(sorted(enumerate(prepared), key=priority, reverse=True), key=priority):
        coverage = []
        for index, hit in bucket:
            a, b = hit['start'], hit['end']
            if hit['role'] == 'tvr':
                if (a < start or b > end or b-a != len(hit['motif'])
                        or hit.get('matched_sequence') != hit['motif']
                        or blocked.find(b'\x01', a-start, b-start) >= 0):
                    continue
            selected.add(index)
            if motif_hit_priority(hit, '')[0] > 0:
                coverage.append((max(start, a), min(end, b)))
        for a, b in coverage:
            if b > a:
                blocked[a-start:b-start] = b'\x01' * (b-a)
    return [hit for index, hit in enumerate(prepared) if index in selected]


def motif_base_counts(start, end, hits, *, priority_label=None, hit_priorities=None):
    """Partition bases once, preserving each hit's local tandem priority."""
    events = defaultdict(Counter)
    events[start]; events[end]
    for index, (label, a, b) in enumerate(hits):
        a, b = max(start, a), min(end, b)
        if b > a:
            priority = hit_priorities[index] if hit_priorities is not None else None
            identity = (label, priority)
            events[a][identity] += 1; events[b][identity] -= 1
    counts, active = Counter(), Counter()
    previous = start
    for position in sorted(events):
        labels = {item[0] for item in active}
        if not active:
            label = 'Unassigned bases'
        elif priority_label in labels:
            label = priority_label
        elif hit_priorities is not None:
            best = max((item[1] for item in active), key=motif_priority_key)
            winners = {name for name, priority in active if motif_priority_key(priority) == motif_priority_key(best)}
            label = (sorted(winners)[0] if len(winners) == 1 or best[0] >= 2 else
                     'Overlapping TVRs (equal length)' if best[0] == 1 else 'Overlapping motifs (equal priority)')
        else:
            label = next(iter(labels)) if len(labels) == 1 else 'Overlapping motifs'
        counts[label] += position-previous
        active.update(events[position]); active = +active
        previous = position
    return counts


def composition_display_counts(counts, *, mismatch_mode=False):
    """Group variants below 0.1% without changing the denominator or source counts."""
    total = sum(counts.values())
    displayed = dict(counts)
    if not mismatch_mode and total:
        rare = [label for label, count in counts.items()
                if (label == 'TSQ' or re.fullmatch(r'[ACGTRYSWKMBDHVN]+', label))
                and 0 < 1000 * count < total]
        if rare:
            displayed['Other variants'] = displayed.get('Other variants', 0) + sum(
                displayed.pop(label) for label in rare)
    return displayed


def composition_section(row, number=5, title="TVR patterns", requested=None, method='tvr_inclusive'):
    """Show base composition in the ring and read prevalence in its center.

    These use different denominators: covered telomere bases versus reads.

    Args:
        row: Source row or output row values.
        number: Number displayed in the report section heading. Default: 5.
        title: Displayed title. Default: 'TVR patterns'.
        requested: Whether the corresponding analysis was explicitly requested. Default: None.
        method: Exported search method; mismatch or tvr_inclusive.

    Returns:
        HTML markup for composition section.
    """
    mismatch_mode = method == 'mismatch'
    attribute = ' data-tvr-requested="false"' if requested is False else ''
    attribute += f' data-repeat-method="{method}"'
    heading = f'<section{attribute}><h2><span class="number">{number}</span>{escape(title)}</h2>'
    if requested is False or row is None or 'base_counts' not in row:
        return ''
    total = sum(row['base_counts'].values())
    if not total:
        return ''
    import plotly.graph_objects as go
    counts = composition_display_counts(row['base_counts'], mismatch_mode=mismatch_mode)
    # A common denominator makes descending base counts descending percentages.
    labels = sorted((label for label, count in counts.items() if count or label == 'Unassigned bases'),
        key=lambda label: (-counts.get(label, 0), label))
    if 'Unassigned bases' not in labels:
        labels.append('Unassigned bases')
    colors = [('#b5bdc7' if label == 'Unassigned bases' else '#5F6875' if label.startswith('Overlapping ') or label == 'Other variants' else motif_color(label)) for label in labels]
    values = [counts.get(label, 0) for label in labels]
    figure = go.Figure(go.Pie(labels=[escape(label) for label in labels], values=values,
        hole=.7, sort=False, marker=dict(colors=colors), textinfo='none', showlegend=False,
        meta=dict(source_base_counts=row['base_counts']),
        hovertemplate='%{label}<br>%{percent} of telomere bases<br>%{value:,} bp<extra></extra>'))
    event_count = row['with_mismatch' if mismatch_mode else 'with_tvr']
    event_label = 'Reads with mismatch hits' if mismatch_mode else 'Reads with TVRs'
    prevalence = 100 * event_count / row['total']
    figure.update_layout(template='plotly_white', height=350, margin=dict(l=10,r=10,t=10,b=10),
        font=dict(family='Segoe UI, Arial', color='#12203c'),
        meta=dict(composition_colors={label: ('#b5bdc7' if label == 'Unassigned bases' else
            '#5F6875' if label.startswith('Overlapping ') or label == 'Other variants' else motif_color(label))
            for label in set(row['base_counts']) | {'Other variants'}}),
        annotations=[dict(x=.5,y=.5,xref='paper',yref='paper',showarrow=False,
            text=(f'{event_label}<br><b>{prevalence:.1f}%</b><br>{event_count:,} / {row["total"]:,} reads'
                  if mismatch_mode else 'Variant-inclusive<br><b>Base composition</b><br>Post-filtered telomeres'),font=dict(size=15))])
    payload = figure.to_json().replace('<', '\\u003c')
    def percent(value):
        """Formatted percentage text, retaining a visible marker for very small positive values.

        Args:
            value: Value to inspect, convert or format.

        Returns:
            Formatted percentage text, retaining a visible marker for very small positive values.
        """
        return '&lt;0.1%' if 0 < 100*value/total < .1 else f'{100*value/total:.1f}%'
    legend = ''.join(f'<li><span class="motif-swatch" style="background:{color}"></span><span>{escape(label)}</span><strong>{percent(value)}</strong></li>' for label,color,value in zip(labels,colors,values))
    interval_name = 'mismatch-inclusive' if mismatch_mode else 'variant-inclusive'
    method_note = (' Canonical includes boundary-clipped canonical matches and takes priority where matches overlap. '
                   'Mismatch contains the remaining coverage from imperfect canonical matches.' if mismatch_mode else '')
    return (heading + f'<p class="note">Base composition within {interval_name} telomeres of post-filtered reads</p>'
        '<div class="read-composition-layout"><div><div class="saved-histogram composition-plot" style="height:350px"></div>'
        f'<script type="application/json" class="histogram-figure">{payload}</script></div>'
        f'<ul class="read-composition-legend">{legend}</ul></div>'
        '<p class="note">Slices and legend: percentage of pooled telomere bases, counted once. '
        + ('Unmatched bases are unassigned. ' if mismatch_mode else
           'Only complete exact TVR matches are retained. Canonical and TSQ matches take priority; a longer TVR overrides them only within an array of at least two consecutive copies. A higher-priority overlap rejects the entire TVR hit. Equally long competing TVRs form an overlap slice. Unmatched bases are unassigned. Variants below 0.1% are grouped as Other variants; percentages still use all telomere bases. ')
        + ('Center: percentage of reads with exported mismatch hits.' if mismatch_mode else
           'Center: pooled base composition.') + method_note + '</p></section>')



def visible_position_motifs(row):
    """Show exact canonical context plus variants covering at least 1% of bases."""
    if not row:
        return set()
    counts = row.get('base_counts', {})
    total = sum(counts.values())
    variants = set(row.get('motifs', {})) | {'TSQ'}
    canonical = {label for label in set(counts) | set(row.get('match_counts', {}))
                 if label.endswith(' (canonical)')
                 and (counts.get(label, 0) > 0 or row.get('match_counts', {}).get(label, 0) > 0)}
    return canonical | {label for label in variants if total and 100 * counts.get(label, 0) >= total}


def positions_section(row, requested=None, title='Canonical and TVR Positions Along Telomeres'):
    """Render source matches already selected by the shared comparison adapter.

    Each tick is one match start, pooled across reads. The analyzed sequence
    orientation is not known to establish distal/proximal biological direction.

    Args:
        row: Source row or output row values.
        requested: True only when specific TVR motifs were selected.

    Returns:
        TVR-position HTML, or an empty string when TVR selection is absent/unknown.
    """
    if requested is not True:
        return ''
    if row is None:
        return ''
    visible = visible_position_motifs(row)
    positions = [p for p in row.get('positions', []) if p['motif'] in visible]
    if not positions:
        return ''
    heading = f'<section><div class="report-section-heading"><h2><span class="number">6</span>{title}</h2></div>'
    import math
    import plotly.graph_objects as go
    maximum_bp = max(p['telomere_length_bp'] for p in positions)
    labels = sorted({p['motif'] for p in positions},
                    key=lambda label: (-row['base_counts'].get(label, 0), label))
    figure = go.Figure()
    dense = any('count' in p for p in positions) or len(positions) > 20000
    if dense:
        # Fixed-width base-pair bins preserve absolute positions and all matches.
        bin_width_bp = max(100, math.ceil(maximum_bp / 200000) * 100)
        bins = max(1, math.ceil(maximum_bp / bin_width_bp))
        counts = {label: [0]*bins for label in labels}
        for hit in positions:
            counts[hit['motif']][min(bins-1, int(hit['offset_bp']/bin_width_bp))] += hit.get('count', 1)
        figure.add_trace(go.Heatmap(x=[(i+.5)*bin_width_bp/1000 for i in range(bins)],
            y=[escape(label) for label in labels],z=[counts[label] for label in labels],
            colorscale='Blues',colorbar=dict(title=dict(text='Matches',side='top'),
                x=1.02,xanchor='left',thickness=16,len=.9,tickfont=dict(size=12)),
            hovertemplate=('%{y}<br>Distance from telomere start: %{x:.3f} kb '
                f'(bin width {bin_width_bp:,} bp)<br>'
                '%{z} exported matches<extra></extra>')))
    else:
        for label in labels:
            hits = [p for p in positions if p['motif'] == label]
            color = motif_color(label)
            # Retain exact motif names instead of concealing multiple motifs as Other.
            figure.add_trace(go.Scatter(x=[p['offset_bp']/1000 for p in hits], y=[escape(label)]*len(hits),
                mode='markers', name=escape(label), marker=dict(symbol='line-ns',size=20,color=color,
                    line=dict(color=color,width=1.5),opacity=.65),
                customdata=[[escape(p['read']),p['start'],p['end'],p['telomere_length_bp']/1000] for p in hits],
                hovertemplate='%{y}<br>%{customdata[0]}<br>Distance from telomere start: %{x:.3f} kb<br>Telomere length: %{customdata[3]:.3f} kb<br>Read positions: %{customdata[1]}–%{customdata[2]} bp (1-based inclusive)<extra></extra>'))
    figure.update_layout(template='plotly_white',height=max(320,55*len(labels)+110),showlegend=False,
        margin=dict(l=180,r=120 if dense else 30,t=45 if dense else 20,b=80,autoexpand=True),font=dict(family='Segoe UI, Arial',color='#12203c'),
        xaxis=dict(title='Distance from telomere start (kb; analyzed sequence)',range=[0,maximum_bp/1000]),
        yaxis=dict(categoryorder='array',categoryarray=[escape(label) for label in labels],autorange='reversed',automargin=True))
    payload=figure.to_json().replace('<','\\u003c')
    display_note = (f'Dense view: all matches grouped into {bin_width_bp:,} bp position bins; color shows match count. ' if dense else 'Each tick marks the start of one complete exact canonical or retained variant match. ')
    return (heading + '<div class="saved-histogram composition-plot"></div>'
        f'<script type="application/json" class="histogram-figure">{payload}</script>'
        f'<p class="note">{display_note}Positions are pooled across post-filtered reads, aligned at the start of each combined variant-inclusive telomere interval. Distances use actual lengths without normalization; the axis extends to the longest represented telomere. '
        'Exact canonical repeats are included for comparison. Variants must represent at least 1% of pooled telomere bases; rows are ordered by descending base percentage. Match positions can overlap between rows and are not base-composition percentages. '
        'Distal/proximal orientation is not established by these exports.</p></section>')
