"""Automatic scientific workbook accompanying each generated dashboard."""
import math
import os
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..reads.browser import read_populations
from ..shared.short_telomeres import short_cutoff_bp
from ..shared.organism import show_km
from .source_policy import km_description
from ..shared.barcode_statistics import barcode_key_statistics, mapping_statistics_available

MISSING = 'Unavailable'
EMPTY = 'Not applicable'


def value(fact):
    """Available metric value, otherwise the enclosing adapter's missing-value marker.

    Args:
        fact: Value together with its availability and provenance.

    Returns:
        Available metric value, otherwise the enclosing adapter's missing-value marker.
    """
    return fact.value if fact and fact.status == 'available' else MISSING


def numeric(v):
    """True for a finite, nonnegative number; boolean values are rejected.

    Args:
        v: Value to inspect or format.

    Returns:
        True for a finite, nonnegative number; boolean values are rejected.
    """
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def build_dashboard_workbook(run, results_root=None, workbook=None, comparisons=None, progress=None, check_cancelled=None):
    """Stream the visible report; original reanalysis sources remain in the project.

    Args:
        run: Imported run model containing barcodes, reads and source evidence.
        results_root: Results directory used to resolve saved scientific exports. Default: None.
        workbook: Existing workbook, when supplied. Default: None.
        comparisons: Precomputed report comparisons; reused when supplied. Default: None.

    Returns:
        Write-only workbook containing barcode summaries and read tables.
    """
    progress = progress or (lambda message: None)
    check_cancelled = check_cancelled or (lambda: None)
    check_cancelled()
    include_km = show_km(run)
    progress('Excel: streaming barcode tables')
    wb = workbook if workbook is not None else Workbook(write_only=True)
    if not wb.write_only:
        raise ValueError('Source workbooks must be retained separately from the report.')
    next_rows, widths = {}, {}
    centered = Alignment(horizontal='center', vertical='center')
    heading_alignment = Alignment(wrap_text=True, horizontal='center', vertical='center')
    heading_font = Font(bold=True, color='FFFFFFFF')
    heading_fill = PatternFill('solid', fgColor='FF18324D')

    def cells(ws, row, formats=None, header=False):
        result = []
        for column, v in enumerate(row, 1):
            if isinstance(v, str) and len(v) > 32767:
                raise ValueError(f'Excel cell limit exceeded in {ws.title}; retain this value in source data.')
            c = WriteOnlyCell(ws, value=v)
            c.alignment = heading_alignment if header or (ws.title == 'Definitions' and column == 2) else centered
            if header:
                c.font, c.fill = heading_font, heading_fill
            if isinstance(v, str):
                c.data_type = 's'
            if formats and column in formats and numeric(v):
                c.number_format = formats[column]
            result.append(c)
        return result

    def sheet(name, headers, second_headers=None, merges=()):
        ws = wb.create_sheet(name)
        widths[ws] = len(headers)
        ws.freeze_panes = 'B3' if second_headers is not None else 'B2'
        ws.sheet_view.showGridLines = False
        ws.row_dimensions[1].height = 60 if second_headers is not None else 48
        for i, title in enumerate(headers, 1):
            ws.column_dimensions[get_column_letter(i)].width = min(44, max(15, len(str(title or ''))+2))
        if name == 'Definitions':
            ws.column_dimensions['B'].width = 105
        for bounds in merges:
            ws.merged_cells.add(bounds)
        if second_headers is not None:
            ws.row_dimensions[2].height = 42
            ws.print_title_rows = '1:2'
            for column in range(8, 8 + 2 * len(methods)):
                ws.column_dimensions[get_column_letter(column)].width = 26
        ws.append(cells(ws, headers, header=True))
        if second_headers is not None:
            ws.append(cells(ws, second_headers, header=True))
        next_rows[ws] = 3 if second_headers is not None else 2
        return ws

    def append(ws, row, formats=None):
        row_number = next_rows[ws]
        if row_number > 1048576 or len(row) > 16384:
            raise ValueError(f'Excel worksheet size limit exceeded: {ws.title}')
        if row_number % 256 == 0:
            check_cancelled()
        if ws.title == 'Definitions':
            ws.row_dimensions[row_number].height = 60
        ws.append(cells(ws, row, formats))
        next_rows[ws] += 1
        return row_number

    from ..overview.comparisons import comparison_data
    from ..reads.density import tvr_enabled, mismatch_enabled
    from ..shared.repeat_categories import tsq_enabled
    comparisons = comparison_data(run) if comparisons is None else comparisons
    compositions = {row['barcode']: row for row in comparisons['composition']}
    tvr_requested = tvr_enabled(run.settings)
    mismatch_requested = mismatch_enabled(run.settings)
    tsq_requested = tsq_enabled(run.settings)
    from ..shared.measurement_statistics import method_statistics, barcode_table_statistics
    methods = [('exact', 'Canonical')]
    if mismatch_requested is True:
        methods.append(('mismatch', 'Including mismatch'))
    if tvr_requested is not False:
        methods.append(('tvr_inclusive', 'Including TVRs (without mismatch)' if mismatch_requested is False else 'Including TVRs (with mismatch)'))
    if tsq_requested is True:
        methods.append(('tsq_inclusive', 'Including TSQ'))
    cutoffs = {short_cutoff_bp(run.settings, barcode) for barcode in run.barcodes}
    cutoff_title = (f"telomere length < {next(iter(cutoffs)):g} bp" if len(cutoffs) == 1 and None not in cutoffs
                    else 'per-barcode cutoff; see Definitions')
    method_fields = [('Median telomere length after filtration (kb)', 'median_bp', 1000),
                     (f'Short telomeres after filtration (%, {cutoff_title})', 'short_percent', 100)]
    show_mapping = mapping_statistics_available(run)
    flat_headers = ['Barcode ID', 'Total number of reads',
        'Median total read length (kb)', 'Telomeric reads before filtration',
        'Telomeric reads before filtration (%)', 'Median total read length of telomeric reads before filtration (kb)',
        'Number of telomeric reads after filtration',
        *[f'{title} - {label}' for title, _, _ in method_fields for _, label in methods],
        *(['Telomeric reads containing TVRs after filtration (%)'] if tvr_requested is not False else []),
        *(['Telomeric reads containing TSQ after filtration (%)'] if tsq_requested is True else []),
        *(['Number of chromosome ends'] if show_mapping else [])]
    top_headers = list(flat_headers)
    sub_headers = [None] * len(flat_headers)
    merges = []
    for column in range(1, len(flat_headers)+1):
        if column <= 7 or column > 7 + 2 * len(methods):
            letter = get_column_letter(column)
            merges.append(f'{letter}1:{letter}2')
    for group_index, (title, _, _) in enumerate(method_fields):
        first = 8 + group_index * len(methods)
        for method_index, (_, label) in enumerate(methods):
            top_headers[first + method_index - 1] = title if method_index == 0 else None
            sub_headers[first + method_index - 1] = label
        if len(methods) > 1:
            merges.append(f'{get_column_letter(first)}1:{get_column_letter(first+len(methods)-1)}1')
    summary = sheet('Barcode summary', top_headers, sub_headers, merges)
    summary_rows = []
    km_keys = ['km_status', 'km_median_bp', 'km_ci_lower_bp', 'km_ci_upper_bp',
        'km_whole_relative_ci_width_pct', 'km_input_read_count', 'km_complete_read_count',
        'km_censored_read_count', 'km_censoring_rate_pct', 'km_reporting_reason']
    km = sheet('Kaplan-Meier', ['Barcode ID', *km_keys]) if include_km else None
    summary_formats = {3:'0.000', 6:'0.000', 5:'0.00%'}
    for index, (_, key, _) in enumerate(method_fields):
        for method_index in range(len(methods)):
            summary_formats[8 + index * len(methods) + method_index] = '0.000' if key == 'median_bp' else '0.00%'
    for extra_index in range(int(tvr_requested is not False) + int(tsq_requested is True)):
        summary_formats[8 + len(method_fields) * len(methods) + extra_index] = '0.00%'

    for barcode_index, barcode in enumerate(run.barcodes):
        check_cancelled()
        progress(f'Stage progress: excel-tables {barcode_index}/{len(run.barcodes)} ({barcode.label})')
        filtered, extra_rows = read_populations(barcode)
        cutoff = short_cutoff_bp(run.settings, barcode)
        source_count = value(barcode.metrics.get('amount_of_telomeres'))
        cutoffs.add(cutoff)
        motif = compositions.get(barcode.label)
        stats = barcode_key_statistics(barcode, run.settings, comparisons['cells'], motif)
        table_stats = barcode_table_statistics(barcode, run.settings)
        measurements = {method: method_statistics(barcode, run.settings, method, 'after') for method, _ in methods}
        def scaled(v, scale=1):
            return v / scale if numeric(v) else v if v == 'Not requested' else MISSING
        summary_row = [barcode.label, value(barcode.metrics.get('total_reads')),
            scaled(table_stats['total_read_length_median_bp'], 1000), scaled(table_stats['detected_reads']),
            scaled(table_stats['detected_percent'], 100), scaled(table_stats['detected_read_length_median_bp'], 1000),
            source_count,
            *[scaled(measurements[method][key], scale) for _, key, scale in method_fields for method, _ in methods],
            *([scaled(table_stats['tvr_read_percent_after'], 100)] if tvr_requested is not False else []),
            *([scaled(table_stats['tsq_read_percent_after'], 100)] if tsq_requested is True else []),
            *([stats['chromosomes'] if stats['chromosomes'] is not None else MISSING] if show_mapping else [])]
        summary_rows.append(summary_row)
        append(summary, summary_row, summary_formats)
        def kb(v):
            """Length converted from base pairs to kilobases, or the missing-value marker.

            Args:
                v: Value to inspect or format.

            Returns:
                Length converted from base pairs to kilobases, or the missing-value marker.
            """
            return v/1000 if numeric(v) else MISSING
        def pct(v):
            """Percentage converted to an Excel fraction, or the missing-value marker.

            Args:
                v: Value to inspect or format.

            Returns:
                Percentage converted to an Excel fraction, or the missing-value marker.
            """
            return v/100 if numeric(v) else MISSING
        columns = [('Read number', lambda r:r['label'], None), ('Read ID', lambda r:r['header'], None),
            ('NanoTel source read number', lambda r:r.get('source_serial'), '#,##0'),
            ('Total read length (kb)', lambda r:kb(r['length']), '0.000'),
            ('Telomere start (bp)', lambda r:r.get('mismatch_start' if mismatch_requested is True else 'canonical_start'), '#,##0'),
            ('Filtration status', lambda r:r['filtration_status'], None),
            ('Filtration reason', lambda r:r.get('filtration_reason'), None),
            ('Canonical telomere length (kb)', lambda r:kb(r['exact_length']), '0.000')]
        if mismatch_requested is True:
            columns += [('Telomere length including mismatch (kb)', lambda r:kb(r['mismatch_length']), '0.000')]
        if tvr_requested is not False:
            columns += [('Telomere length including TVRs (kb)', lambda r:kb(r['tvr_length']), '0.000')]
        if tsq_requested is True:
            columns += [('Telomere length including TSQ (kb)', lambda r:kb(r['tsq_length']), '0.000'),
                        ('TSQ content (%)', lambda r:pct(r['tsq']), '0.00%')]
        columns += [('Canonical repeat density (%)', lambda r:r['exact_density'], '0.00%')]
        if mismatch_requested is True:
            columns += [('Repeat density including mismatch (%)', lambda r:r['mismatch_density'], '0.00%')]
        if tvr_requested is not False:
            columns += [('TVR content (%)', lambda r:pct(r['tvr']), '0.00%'),
                        ('Canonical content (%)', lambda r:pct(r['canonical']), '0.00%'),
                        ('TVR patterns', lambda r:', '.join(r['tvr_patterns']) if r.get('tvr_patterns') is not None else MISSING, None)]
        if show_mapping:
            columns += [('Chromosome', lambda r:', '.join(r['chromosomes']) or MISSING, None)]
        retained_ids = {record['read_id'] for record in barcode.metrics['filtered_length_records'].value} if filtered is not None else set()
        def read_order(record):
            match = re.fullmatch(r'(?:Read\s+)?(\d+)', str(record.get('label', '')))
            return int(match.group(1)) if match else math.inf
        before_filter = sorted(list(filtered or []) + extra_rows, key=read_order)
        for record in before_filter:
            record['filtration_status'] = ('Passed' if record['id'] in retained_ids else 'Filtered out') if filtered is not None else 'Unavailable'
        for name, records in [(barcode.label, before_filter)]:
            barcode_sheet = sheet(name,[c[0] for c in columns])
            for record in records or []:
                values = [column[1](record) for column in columns]
                append(barcode_sheet, [v if v is not None else MISSING for v in values],
                       {i:c[2] for i,c in enumerate(columns,1) if c[2]})
        if km is not None:
            reportable = value(barcode.metrics.get('km_status')) == 'reportable'
            append(km, [barcode.label, *[value(barcode.metrics.get(k)) if reportable or k not in
                {'km_median_bp', 'km_ci_lower_bp', 'km_ci_upper_bp'} else MISSING for k in km_keys]])
    if run.barcodes:
        progress(f'Stage progress: excel-tables {len(run.barcodes)}/{len(run.barcodes)} (complete)')
    progress('Excel: formatting tables')
    definitions = sheet('Definitions', ['Field', 'Definition'])
    cutoff_note = ('Telomere length < '+str(next(iter(cutoffs)))+' bp. ') if len(cutoffs)==1 and None not in cutoffs else 'Per-barcode cutoffs are listed below. '
    for row in [
        ['TSQ and TVR separation', 'TSQ and ordinary TVRs have independent canonical-inclusive telomere calls. Base percentages share the combined telomere interval. TSQ-covered bases are excluded from ordinary TVR base coverage; overlapping variants are not counted twice. Legacy combined lengths cannot be split without a new NanoTel analysis.'],
        ['Measurement methods', 'Canonical: without mismatch or TVR. Mismatch: recorded canonical mismatch-inclusive call without TVR. TVR: recorded TVR-inclusive call using the run matching settings. Methods share the saved filtered membership; no new filtering or detection is run.'],
        ['Before/after filtration', 'Before uses the complete exported detected population. After uses saved filtered record identities. Medians use measured telomere lengths only; short percentages use those same non-missing lengths as denominator and telomere length strictly below the recorded cutoff. Zero measured telomere lengths have no defined median or percentage.'],
        ['Barcode sheets', 'Barcode summary contains barcode-level Key Statistics. Each barcode sheet combines all imported before-filtration telomeric records with a Filtration status column. These are detected summary records, not necessarily all input reads.'],
        ['After filtering', 'The same exported filtered population used by the dashboard.'],
        ['Short telomeres', cutoff_note+'Telomere length strictly below the recorded cutoff. Each method and population uses its non-missing measured telomere lengths as denominator. Excel stores fractions formatted as percentages.'],
        ['Median telomere length', 'Reported after filtration, separately for each enabled measurement method.'],
        ['TVR-positive reads (%)', 'Percentage of retained telomeric reads containing at least one TVR. The denominator is all retained telomeric reads, not bases. Missing motif evidence is not treated as zero.'],
        ['Total read length medians', 'Median total read length uses all input reads. The telomeric read length median uses detected telomeric reads before filtration. Neither is a median of barcode medians.'],
        *[[f'Short cutoff - {barcode.label}', str(short_cutoff_bp(run.settings, barcode)) + ' bp'] for barcode in run.barcodes if len(cutoffs) != 1],
        ['KM', 'Source-assessed pre-edge KM population; distinct from final-filtered reads. No refitting or pooling of KM medians. Estimates withheld by the source remain unavailable. KM sheet is shown only when KM was explicitly enabled in the recorded settings.'],
        ['Missing values', 'Unavailable is missing/invalid/incomplete information. Not applicable is an undefined statistic for an empty population. Zero remains numeric.'],
        ['Source data', 'Reanalysis uses the complete results folder, including supporting_data/source_data.zip and saved alignments. This Excel is a presentation report, not a standalone reanalysis archive.'],
        ['Scope', 'Automatic snapshot of all imported barcodes. Browser-only renaming/exclusion is not applied to this file. Plot images and density/motif track arrays remain in the dashboard and original scientific exports.'],
    ]:
        if include_km or not km_description(row):
            append(definitions, row)
    for ws in wb:
        last = next_rows[ws]-1
        ws.auto_filter.ref = f'A{2 if ws is summary else 1}:{get_column_letter(widths[ws])}{last}'
    wb.active = 0
    wb._barcode_summary = dict(headers=top_headers, subheaders=sub_headers,
                               merges=merges, formats=summary_formats, rows=summary_rows)
    return wb


def write_dashboard_workbook(run, destination, results_root=None, comparisons=None, progress=None, check_cancelled=None):
    """Save imported facts atomically without refitting KM or scientific filters.

    Args:
        run: Imported run model containing barcodes, reads and source evidence.
        destination: Path where the new output is written.
        results_root: Results directory used to resolve saved scientific exports. Default: None.
        comparisons: Precomputed report comparisons; reused when supplied. Default: None.

    Returns:
        Path to the completed Excel workbook.
    """
    destination = Path(destination)
    progress = progress or (lambda message: None)
    check_cancelled = check_cancelled or (lambda: None)
    from .barcode_summary_pdf import validate_pdf_dependencies
    check_cancelled()
    validate_pdf_dependencies()
    wb = Workbook(write_only=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix('.tmp.xlsx')
    try:
        build_dashboard_workbook(run, results_root, workbook=wb, comparisons=comparisons, progress=progress, check_cancelled=check_cancelled)
        progress('Excel: saving workbook to disk')
        from .workbook_io import save_cancellable
        with temporary.open('w+b') as stream:
            save_cancellable(wb, stream, check_cancelled)
        check_cancelled()
        os.replace(temporary, destination)
        progress('PDF: saving barcode summary')
        from .barcode_summary_pdf import write_barcode_summary_pdf
        write_barcode_summary_pdf(run.label, wb._barcode_summary,
                                 destination.with_name('barcode_summary.pdf'), check_cancelled)
    finally:
        from .workbook_io import close_streaming_workbook
        close_streaming_workbook(wb)
        temporary.unlink(missing_ok=True)
    return destination
