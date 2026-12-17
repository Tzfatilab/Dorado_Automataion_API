"""Presentation-only comparisons of exported, post-filtered telomere records."""
from collections import Counter, defaultdict
from html import escape
from statistics import mean, median, quantiles
import re
from dorado_workflow.reports.shared.colors import motif_color
from dorado_workflow.reports.barcode.repeats import composition_section, visible_position_motifs, select_whole_tvr_hits
from dorado_workflow.reports.reads.density import tvr_enabled, mismatch_enabled, motif_display_label
from ..shared.repeat_categories import tsq_pattern, tsq_enabled, variants_enabled, variant_panel_title
from ..shared.mapping_labels import chromosome_end_label, chromosome_sort_key
from ..interactive.identities import read_label


def mismatch_composition(barcode):
    """Summarize exported mismatch hits without searching sequences again.

    Args:
        barcode: Barcode record containing the filtered population and motif tracks.

    Returns:
        Composition record, or None when required exports are incomplete.
    """
    from ..interactive.repeat_summary import summarize_mismatch_tracks
    population = barcode.metrics.get('filtered_length_records')
    if not population or population.status != 'available' or not population.value:
        return None
    reads = {read.id: read for read in barcode.reads}
    bases, motifs, matches = Counter(), Counter(), Counter()
    with_mismatch = 0
    for record in population.value:
        read = reads.get(record['read_id'])
        if read is None:
            return None
        compact = read.metrics.get('mismatch_summary')
        summary = compact.value if compact and compact.status == 'available' else summarize_mismatch_tracks(read)
        if summary is None:
            return None
        bases.update(summary['base_counts'])
        matches.update(summary['match_counts'])
        motifs.update(summary['mismatch_motifs'])
        with_mismatch += bool(summary['mismatch_motifs'])
    return dict(barcode=barcode.label, total=len(population.value), with_mismatch=with_mismatch,
                base_counts=dict(bases), motifs=dict(motifs), match_counts=dict(matches),
                method='mismatch')


class _PositionCollector:
    """Keep sparse match details, switching to bounded 100 bp bins for dense data."""

    def __init__(self):
        self.positions = []
        self.bins = None

    def _add_bin(self, position):
        key = (position['motif'], position['offset_bp'] // 100)
        if key not in self.bins:
            self.bins[key] = dict(motif=key[0], offset_bp=key[1] * 100,
                                 telomere_length_bp=position['telomere_length_bp'], count=0)
        cell = self.bins[key]
        cell['count'] += 1
        cell['telomere_length_bp'] = max(cell['telomere_length_bp'], position['telomere_length_bp'])

    def add(self, position):
        if self.bins is not None:
            self._add_bin(position)
            return
        self.positions.append(position)
        if len(self.positions) > 20000:
            self.bins = {}
            for item in self.positions:
                self._add_bin(item)
            self.positions.clear()

    def records(self):
        return self.positions if self.bins is None else list(self.bins.values())


def comparison_data(run):
    """Build TVR summaries and chromosome length groups from exported reads.

    TVR matches must be complete inside the exported interval and pass motif
    overlap priority. Read prevalence counts each motif once per read; composition
    counts each base once. Full-export positions are collected independently of
    compact summaries. Exact canonical matches provide comparison context; variants
    must cover at least 1% of bases. Dense positions are accumulated in 100 bp bins.
    Chromosome ends retain explicit paired annotations. Human/Mouse reference
    Head/Tail labels display as p/q; ambiguous end assignments remain excluded.
    When only one-mismatch analysis was requested, a separate mismatch summary
    drives the repeat panels without changing TVR counts or chromosome groups.

    Args:
        run: Imported run model containing barcodes, reads and source evidence.

    Returns:
        TVR/mismatch composition, chromosome cells, omitted barcodes and panel mode.
    """
    from ..interactive.repeat_summary import summarize_tracks

    composition, groups, omitted = [], defaultdict(list), []
    mismatch_mode = tvr_enabled(run.settings) is False and tsq_enabled(run.settings) is not True and mismatch_enabled(run.settings) is True
    mismatch_rows, mismatch_omitted = [], []
    observations = defaultdict(list)
    for barcode in run.barcodes:
        if mismatch_mode:
            mismatch_row = mismatch_composition(barcode)
            if mismatch_row is None:
                mismatch_omitted.append(barcode.label)
            else:
                mismatch_rows.append(mismatch_row)
        lengths = barcode.metrics.get("filtered_length_records")
        if not lengths or lengths.status != "available":
            omitted.append(barcode.label)
            continue
        by_id = {read.id: read for read in barcode.reads}
        rows = lengths.value
        with_tvr, covered, motifs = 0, 0, Counter()
        match_counts = Counter()
        base_counts = Counter()
        positions = []
        for item in rows:
            read = by_id.get(item["read_id"])
            if read is None:
                continue
            compact = read.metrics.get('repeat_summary')
            if not mismatch_mode:
                summary = compact.value if compact and compact.status == 'available' else summarize_tracks(read)
                if summary is not None:
                    covered += 1
                    base_counts.update(summary['base_counts'])
                    match_counts.update(summary['match_counts'])
                    found = set(summary['tvr_motifs']) - {tsq_pattern(run.settings)}
                    with_tvr += bool(found)
                    motifs.update(found)
            if read.alignments.status != "available":
                continue
            organism = run.organism.value if run.organism.status == 'available' else None
            chromosomes = {label for alignment in read.alignments.value
                           if (label := chromosome_end_label(alignment, organism)) is not None}
            # Do not assign a molecule to an arbitrary best alignment. Same-
            # end multimapping contributes once; reads with several possible
            # chromosome ends are excluded from this end-specific summary.
            if len(chromosomes) == 1:
                key = (barcode.label, next(iter(chromosomes)))
                groups[key].append(item["length_bp"])
                # Retain molecule identity beside each value for read-level clicks.
                label = read_label(read)
                observations[key].append(dict(read_id=read.id, barcode_id=barcode.id,
                    label=label, length_kb=item['length_bp']/1000))
        if rows and covered == len(rows):
            entry = dict(barcode=barcode.label, total=len(rows), with_tvr=with_tvr,
                         without_tvr=len(rows)-with_tvr, motifs=dict(motifs),
                         match_counts=dict(match_counts), base_counts=dict(base_counts), positions=positions)
            visible = visible_position_motifs(entry)
            # Compact counts do not replace Full-mode coordinates. Collect
            # positions independently, including exact canonical comparison context.
            collector = _PositionCollector()
            if visible:
                for item in rows:
                    read = by_id[item['read_id']]
                    track = read.tracks.get('motifs')
                    interval = read.calls.get('tvr_inclusive', {}).get('interval')
                    if (not track or track.status != 'available' or not interval
                            or interval.status != 'available' or 'tvr_inclusive' not in track.value['methods']):
                        continue
                    start, end = interval.value['start'], interval.value['end']
                    hits = [h for h in track.value['matches'] if h['method'] == 'tvr_inclusive'
                            and h['end'] > start and h['start'] < end]
                    label_for_read = read_label(read)
                    for hit in select_whole_tvr_hits(start, end, hits, tsq_pattern(run.settings)):
                        label = motif_display_label(hit)
                        canonical = (hit['role'] == 'canonical'
                                     and hit.get('matched_sequence') == hit['motif']
                                     and hit['end'] - hit['start'] == len(hit['motif'])
                                     and hit['start'] >= start and hit['end'] <= end)
                        if (hit['role'] == 'tvr' or canonical) and label in visible:
                            collector.add(dict(motif=label, offset_bp=hit['start']-start,
                                telomere_length_bp=end-start, start=hit['start']+1,
                                end=hit['end'], read=label_for_read))
            entry['positions'] = collector.records()
            composition.append(entry)
        else:
            omitted.append(barcode.label)
    # Presentation quartiles use linear interpolation (inclusive/type 7).
    # Single-read groups have coincident quartiles, not a fabricated spread.
    cells = []
    for (b, c), values in groups.items():
        q1, _, q3 = quantiles(values, n=4, method='inclusive') if len(values) > 1 else [values[0]] * 3
        cells.append(dict(barcode=b, chromosome=c, mean_kb=mean(values)/1000, median_kb=median(values)/1000,
                          q1_kb=q1/1000, q3_kb=q3/1000, reads=len(values), observations=observations[(b,c)]))
    return dict(composition=composition, cells=cells, omitted=omitted,
                mismatch_composition=mismatch_rows, mismatch_omitted=mismatch_omitted,
                repeat_method='mismatch' if mismatch_mode else 'tvr_inclusive', repeat_title=variant_panel_title(run.settings))


def overview_composition_section(data, requested=None):
    """Pool available complete barcodes and disclose any excluded barcodes.

    Args:
        data: Source data or presentation records for this operation.
        requested: Whether the corresponding analysis was explicitly requested. Default: None.

    Returns:
        HTML markup for overview composition section.
    """
    mismatch_mode = data.get('repeat_method') == 'mismatch'
    if requested is False and not mismatch_mode:
        return composition_section(None, number=4, title='TVR patterns', requested=False)
    rows = data['mismatch_composition'] if mismatch_mode else data['composition']
    if not rows:
        return ''
    count_field = 'with_mismatch' if mismatch_mode else 'with_tvr'
    pooled = None
    if rows:
        bases = Counter()
        for row in rows:
            bases.update(row['base_counts'])
        pooled = dict(base_counts=dict(bases), total=sum(row['total'] for row in rows))
        pooled[count_field] = sum(row[count_field] for row in rows)
    title = 'Mismatch patterns' if mismatch_mode else data.get('repeat_title', 'TVR patterns')
    section = composition_section(pooled, number=4, title=title,
                                  method='mismatch' if mismatch_mode else 'tvr_inclusive')
    if pooled and 'class="histogram-figure"' in section:
        section = section.replace('class="saved-histogram composition-plot"',
            'id="overview-composition" class="saved-histogram composition-plot"')
        section = section.replace('</section>',
            '<script>(()=>{const plot=document.getElementById("overview-composition");'
            'const figure=JSON.parse(plot.nextElementSibling.textContent);'
            'Plotly.newPlot(plot,figure.data,figure.layout,{responsive:true,displaylogo:false});})();</script></section>')
    omitted = data['mismatch_omitted'] if mismatch_mode else data['omitted']
    if omitted and section:
        coverage = (f"Showing {len(rows)} barcodes and {pooled['total']:,} post-filtered reads with complete motif exports. "
                    if pooled else "No barcodes have complete motif exports. ")
        section = section.replace('</section>', '<p class="note">' + coverage +
            'Excluded because motif data is incomplete or unavailable: ' +
            escape(', '.join(omitted)) +
            '. Missing data is not counted as zero.</p></section>')
    return section


def comparison_figures(run, data=None):
    """Build charts 4/5; missing cells remain gaps, never zero-length telomeres.

    Args:
        run: Imported run model containing barcodes, reads and source evidence.
        data: Source data or presentation records for this operation. Default: None.

    Returns:
        Ordered comparison-chart descriptors and their figures or HTML.
    """
    import plotly.graph_objects as go
    data = comparison_data(run) if data is None else data
    heatmap = go.Figure()
    cells = data["cells"]
    if cells:
        chroms = sorted({c["chromosome"] for c in cells}, key=chromosome_sort_key)
        barcodes = [b.label for b in run.barcodes]
        lookup = {(c["barcode"],c["chromosome"]):c for c in cells}
        heatmap.add_trace(go.Heatmap(x=chroms,y=[b.replace("barcode","BC") for b in barcodes],
            z=[[lookup.get((b,c),{}).get("mean_kb") for c in chroms] for b in barcodes],
            customdata=[[lookup.get((b,c),{}).get("reads",0) for c in chroms] for b in barcodes],
            colorscale="RdYlBu_r",xgap=1,ygap=1,hoverongaps=False,
            colorbar=dict(title="Average telomere<br>length (kb)"),
            hovertemplate="%{y} / %{x}<br>Average: %{z:.3f} kb<br>%{customdata} reads<extra></extra>"))
    heatmap.update_layout(xaxis_title="Chromosome",yaxis_title="Barcode",yaxis_autorange="reversed")
    panels = []
    composition = overview_composition_section(data, requested=variants_enabled(run.settings))
    if composition:
        panels.append((4, "Mismatch patterns" if data.get('repeat_method') == 'mismatch' else variant_panel_title(run.settings),
                       None, composition))
    from ..shared.barcode_statistics import mapping_statistics_available
    if cells and mapping_statistics_available(run):
        panels.append((5, "Average Telomere Length by Chromosome and Barcode", heatmap,
                       "Post-filtered telomere lengths; explicit chromosome annotations or chrN/chrN_Head/chrN_Tail labels. Cross-chromosome ambiguous reads excluded; gaps mean unavailable."))
    return panels
