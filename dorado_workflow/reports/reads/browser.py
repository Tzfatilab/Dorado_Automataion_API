"""Offline read browser over the exported post-filtered population.

Base coverage is partitioned from exported motif evidence without searching sequences.
"""
import json
from html import escape
from collections import Counter
from dorado_workflow.reports.shared.colors import motif_color
from pathlib import Path
from ..barcode.repeats import COMPOSITION_POLICY
from ..interactive.identities import read_label, serial_number
from ..interactive.repeat_summary import exclusive_repeat_content, summarize_tracks
from ..shared.filter_reasons import short_filter_reason, FILTER_REASON_JAVASCRIPT
from dorado_workflow.reports.reads.density import read_track_data, READ_TRACK_SCRIPT, motif_display_label


def read_rows(barcode, include_unfiltered=False, plot_folder=None, include_tracks=False, exclude_ids=()):
    """Join exported records without changing the scientific population.

    Callers combining already formatted filtered rows with additional records
    can skip those IDs instead of rebuilding their motif and mapping summaries.

    Args:
        barcode: Imported Barcode record containing reads, metrics and evidence.
        include_unfiltered: Whether to include detected reads outside the filtered population. Default: False.
        plot_folder: Barcode folder containing saved per-read plots and sequences. Default: None.
        include_tracks: Whether to include saved per-read track data. Default: False.
        exclude_ids: Stable read identifiers to omit. Default: ().

    Returns:
        Read-table records, or None when the required population is unavailable.
    """
    population = barcode.metrics.get('filtered_length_records')
    available = population and population.status == 'available'
    if not available and not include_unfiltered:
        return None
    records = list(population.value) if available else []
    retained = {record['read_id'] for record in records}
    if include_unfiltered:
        records.extend(dict(read_id=read.id, original_id=read.original_id, length_bp=None)
                       for read in barcode.reads if read.id not in retained)
    reads = {read.id: read for read in barcode.reads}
    rows = []
    already_formatted = set(exclude_ids)
    for record in records:
        if record.get("read_id") in already_formatted:
            continue
        read = reads.get(record.get('read_id'))
        length = read.metrics.get('read_length') if read else None
        serial = read.metrics.get('read_number') if read else None
        # Assigned once for the complete barcode, independently of UI sorting.
        label = read_label(read) if read else record['original_id'].split()[0]
        chromosomes, assignments = set(), set()
        if read and read.alignments.status == 'available':
            # Keep each chromosome paired with its own explicitly labeled end.
            for alignment in read.alignments.value:
                chromosome, arm = alignment.get('chromosome'), alignment.get('arm')
                if chromosome and chromosome.status == 'available':
                    chromosome_label = str(chromosome.value)
                    if arm and arm.status == 'available':
                        end = str(arm.value)
                        assignments.add((chromosome_label, end))
                        chromosome_label += end if end in {'p', 'q'} else '_' + end
                    chromosomes.add(chromosome_label)
        def measurement(key):
            """Available read metric value, or None when unavailable.

            Args:
                key: Lookup key or field name.

            Returns:
                Available read metric value, or None when unavailable.
            """
            fact = read.metrics.get(key) if read else None
            return fact.value if fact and fact.status == 'available' else None
        # Show exported motif evidence even when an older coverage file cannot
        # support percentages for the expanded interval. Counts are not coverage.
        motif_counts = None
        track = read.tracks.get('motifs') if read else None
        interval = read.calls.get('tvr_inclusive', {}).get('interval') if read else None
        if (track and interval and track.status == 'available' and interval.status == 'available'
                and 'tvr_inclusive' in track.value['methods']):
            counts = Counter(motif_display_label(hit) for hit in track.value['matches']
                if hit['method'] == 'tvr_inclusive' and hit['role'] == 'tvr'
                and hit['end'] > interval.value['start'] and hit['start'] < interval.value['end'])
            motif_counts = [dict(motif=motif, count=count, color=motif_color(motif))
                            for motif, count in sorted(counts.items())]
        compact = read.metrics.get('repeat_summary') if read else None
        tvr_patterns = (sorted(compact.value['tvr_motifs']) if compact and compact.status == 'available'
                        else sorted({hit['motif'] for hit in track.value['matches']
                             if hit['method'] == 'tvr_inclusive' and hit['role'] == 'tvr'
                             and hit['end'] > interval.value['start'] and hit['start'] < interval.value['end']})
                        if motif_counts is not None else None)
        # Use the pie's exclusive partition for both cards and table exports.
        # Older compact summaries lack the coordinates needed to resolve overlap.
        summary = compact.value if compact and compact.status == 'available' else None
        if not summary or summary.get('composition_policy') != COMPOSITION_POLICY:
            summary = summarize_tracks(read) if read else None
        content = exclusive_repeat_content(summary)
        pattern = measurement('tsq_pattern') or 'AACCGC'
        if tvr_patterns is not None:
            tvr_patterns = [motif for motif in tvr_patterns if motif != pattern]
        def call_length(method):
            """Exported length for the selected calling method, or None when unavailable.

            Args:
                method: Exported telomere-calling method.

            Returns:
                Exported length for the selected calling method, or None when unavailable.
            """
            fact = read.calls.get(method, {}).get('reported_length') if read else None
            return fact.value if fact and fact.status == 'available' else None
        def call_density(method):
            """Exported density for the selected calling method, or None when unavailable.

            Args:
                method: Exported telomere-calling method.

            Returns:
                Exported density for the selected calling method, or None when unavailable.
            """
            fact = read.calls.get(method, {}).get('density') if read else None
            return fact.value if fact and fact.status == 'available' else None
        def call_start(method):
            interval = read.calls.get(method, {}).get('interval') if read else None
            return interval.value['start'] + 1 if interval and interval.status == 'available' else None
        rows.append(dict(source_note=('Saved NanoTel read details. This read is outside the displayed filtered population and is excluded from filtered summary statistics.' if include_unfiltered and record['read_id'] not in retained else None),
                         motifs=motif_counts, tvr_patterns=tvr_patterns, exact_length=call_length('exact'), mismatch_length=call_length('mismatch'), exact_density=call_density('exact'), mismatch_density=call_density('mismatch'), tvr_length=call_length('tvr_only' if measurement('tsq_requested') is True else 'tvr_inclusive'),
                         tsq_length=call_length('tsq_inclusive'), tsq=measurement('tsq_pct'), tsq_bp=measurement('tsq_bp'), canonical=measurement('canonical_pct'), tvr=measurement('tvr_pct'),
                         tvr_bp=measurement('tvr_bp'), overlap=measurement('repeat_overlap_bp'),
                         unassigned=measurement('repeat_unassigned_bp'), id=read.id if read else None,
                         header=read.original_id if read else record['original_id'],
                         label=label, source_serial=serial.value if serial and serial.status == 'available' else None,
                         canonical_start=call_start('exact'), mismatch_start=call_start('mismatch'),
                         filtration_reason='-' if record['read_id'] in retained else short_filter_reason(measurement('filter_reason')),
                         filtration_reason_detail='-' if record['read_id'] in retained else measurement('filter_reason'),
                         telomere=record['length_bp'],
                         length=length.value if length and length.status == 'available' else None,
                         chromosomes=sorted(chromosomes),
                         mapping_assignments=[dict(chromosome=chromosome, arm=arm)
                                              for chromosome, arm in sorted(assignments)]))
        rows[-1].update(content)
        if include_tracks:
            rows[-1]['track_data'] = read_track_data(read, plot_folder)
    return rows


def saved_completeness(folder):
    """Recover legacy statuses only for the verified final-histogram population.

    A zero unknown count plus the exhaustive censored list identifies complete
    reads, but only after IDs and all counts agree with the final summary.

    Args:
        folder: Directory used to locate or store artifacts.

    Returns:
        Read-ID/status dictionary for the verified saved histogram population.
    """
    import csv
    import re
    from html import unescape
    if folder is None:
        return {}
    folder = Path(folder)
    summary = folder / (folder.name + '_filtered_sorted_summary.csv')
    figure = folder / 'report_details' / (folder.name + '_telomere_histogram.plotly.json')
    if not summary.is_file() or not figure.is_file():
        return {}
    try:
        plot = json.loads(figure.read_text(encoding='utf-8'))
        title = plot.get('layout', {}).get('title', {})
        title = title.get('text', '') if isinstance(title, dict) else str(title)
        count = re.search(r'Final-filtered reads.*?complete: (\d+) \| censored: (\d+) \| unknown: (\d+)', title)
        if not count or int(count[3]) != 0:
            return {}
        with summary.open(encoding='utf-8-sig', newline='') as stream:
            records = list(csv.DictReader(stream))
        ids = [row['sequence_ID'] for row in records]
        censored = {unescape(header) for trace in plot.get('data', [])
                    if trace.get('name') == 'Censored reads (observed lengths)'
                    for header in trace.get('text', [])}
        complete_count, censored_count = int(count[1]), int(count[2])
        if (len(set(ids)) != len(ids) or len(ids) != complete_count + censored_count
                or len(censored) != censored_count or not censored.issubset(set(ids))):
            return {}
        return {header: 'censored' if header in censored else 'complete' for header in ids}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def saved_filter_reasons(folder):
    """Join explicitly exported NanoTel reasons; reject ambiguous source IDs.

    Args:
        folder: Directory used to locate or store artifacts.

    Returns:
        Dictionary mapping saved read identities to their filtering reasons.
    """
    import csv
    if folder is None:
        return {}
    folder = Path(folder)
    path = folder / 'report_details' / (folder.name + '_filter_reasons.csv')
    if not path.is_file():
        return {}
    reasons = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for record in csv.DictReader(stream):
            header, reason = record.get('sequence_ID'), record.get('reason')
            if header and reason:
                reasons[header] = None if header in reasons else reason
    return reasons


def read_populations(barcode):
    """Prepare lightweight read-table rows once for HTML and Excel."""
    cached = getattr(barcode, '_report_rows', None)
    if cached is None:
        rows = read_rows(barcode)
        ids = {record['read_id'] for record in barcode.metrics['filtered_length_records'].value} if rows is not None else set()
        extras = read_rows(barcode, include_unfiltered=True, exclude_ids=ids)
        # Original table order means report number order, not the source CSV's
        # length-based sorting. User-selected sorts keep the assigned labels.
        order = lambda row: serial_number(row['label'].removeprefix('Read ')) or float('inf')
        if rows is not None:
            rows.sort(key=order)
        extras.sort(key=order)
        cached = (rows, extras)
        barcode._report_rows = cached
    return cached


def reads_section(barcode, results_root=None, show_completeness=True, summary_only=False, track_sink=None):
    """Embed JSON safely; the browser inserts all source text with textContent.

    Args:
        barcode: Imported Barcode record containing reads, metrics and evidence.
        results_root: Results directory used to resolve saved scientific exports. Default: None.
        show_completeness: Whether the table includes read-completeness status. Default: True.
        summary_only: Whether to omit individual-read pages from the report. Default: False.

    Returns:
        HTML markup for reads section.
    """
    folder = None
    if results_root is not None:
        root = Path(results_root)
        candidates = [root / 'nanotel' / 'supporting_data' / barcode.label,
                      root / 'supporting_data' / barcode.label,
                      root / 'nanotel' / barcode.label, root / barcode.label, root]
        folder = next((p for p in candidates if p.name == barcode.label and p.is_dir()), None)
        if folder is None:
            from ..storage.saved_sources import source_folders
            for base in (root / 'nanotel', root):
                if barcode.label in source_folders(base):
                    # A recalculated report references immutable original details;
                    # no empty local barcode directory is needed to read sequences.
                    folder = base / barcode.label
                    break
    rows, extra_rows = read_populations(barcode)
    by_id = {read.id: read for read in barcode.reads}
    # Keep images/coordinates out of the searchable table payload. Only the
    # selected read's track JSON is parsed, rather than every image at startup.
    completeness = saved_completeness(folder) if show_completeness else {}
    filter_reasons = saved_filter_reasons(folder)
    track_scripts = []
    for row in (rows or []) + extra_rows:
        if show_completeness:
            row['completeness'] = completeness.get(row['header'])
        row['nanotel_filter_reason_detail'] = filter_reasons.get(row['header'])
        row['nanotel_filter_reason'] = short_filter_reason(row['nanotel_filter_reason_detail'])
        data = read_track_data(by_id.get(row['id']), folder) if not summary_only else None
        if data is not None and track_sink is not None:
            track_scripts.append(track_sink(row['id'], data))
        elif data is not None:
            encoded = json.dumps(data, ensure_ascii=True, separators=(',', ':')).replace('<', '\\u003c')
            track_scripts.append('<script type="application/json" id="read-tracks-' +
                escape(row['id'], quote=True) + '">' + encoded + '</script>')
    payload = json.dumps(rows, ensure_ascii=True).replace('<', '\\u003c')
    extra_payload = json.dumps(extra_rows, ensure_ascii=True).replace('<', '\\u003c')
    return ('<section class="read-browser" data-summary-only="'+str(summary_only).lower()+'">')+'''<div class="reads-toolbar">
<h2><span class="number">8</span>Reads <small class="read-total"></small></h2>
<div class="read-controls"><label>Search <input class="read-search" type="search" placeholder="Search reads..."></label><label>Show <select class="read-limit"><option>10</option><option>25</option><option>50</option><option>100</option></select></label>
</div></div><p class="note">Post-filtered telomeric reads. Canonical/TVR percentages use unique matched bases within the TVR-inclusive telomere interval. Categories may overlap; they need not sum to 100%. Missing exports remain unavailable.</p>
<div class="reads-scroll"><table class="reads-table"><thead><tr><th>Read number</th><th>Total read length (kb)</th><th>Telomere start (bp)</th><th>TVR%</th><th>Canonical telomere length (kb)</th><th>Telomere length including mismatch (kb)</th><th>Telomere length including TVRs (kb)</th><th>Canonical repeat (%)</th><th>Status</th><th>Filtration reason</th><th>Chromosome</th><th>TVR patterns</th></tr></thead><tbody></tbody></table></div>
<p class="read-status" role="status"></p><nav class="read-pagination" aria-label="Read pages"></nav>
<script type="application/json" class="read-data">''' + payload + '</script><script type="application/json" class="read-details">' + extra_payload + '</script>' + ''.join(track_scripts) + '</section>'


# Browser code is packaged separately but embedded for offline navigation.
READ_REPEAT_SCRIPT = '<script>\n' + (Path(__file__).parents[1] / 'assets' / 'read_repeats.js').read_text(encoding='utf-8') + '\n</script>'
READ_SCRIPT = READ_TRACK_SCRIPT + READ_REPEAT_SCRIPT + '<script>\n' + FILTER_REASON_JAVASCRIPT + '\n' + (Path(__file__).parents[1] / 'assets' / 'read_browser.js').read_text(encoding='utf-8') + '\n</script>'
