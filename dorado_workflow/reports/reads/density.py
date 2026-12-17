"""Source-only adapters for the interactive per-read density and motif tracks."""
from pathlib import Path
from ..barcode.repeats import COMPOSITION_POLICY
from dorado_workflow.reports.shared.colors import motif_color


def mismatch_enabled(settings):
    """Use the recorded option, not the existence of a duplicated export series.

    Args:
        settings: Recorded analysis settings and their availability.

    Returns:
        True or False for a recorded matching mode; None when the mode is unknown.
    """
    if not settings or settings.status != 'available' or not isinstance(settings.value, dict):
        return None
    options = settings.value.get('nanotel_analysis', settings.value)
    value = options.get('max_mismatch') if isinstance(options, dict) else None
    if type(value) not in (int, float, str):
        return None
    if value in (0, '0'):
        return False
    if value in (1, '1'):
        return True
    return None


def tvr_enabled(settings):
    """Distinguish an explicit empty TVR selection from unknown legacy settings.

    Args:
        settings: Recorded analysis settings and their availability.

    Returns:
        True or False for a recorded TVR selection; None when selection is unknown.
    """
    from ..shared.repeat_categories import ordinary_tvr_enabled
    return ordinary_tvr_enabled(settings)


def saved_read_sequence(folder, serial, header, length):
    """Load NanoTel's analyzed-orientation FASTA, verifying identity and length.

    Do not fall back to raw FASTQ: its orientation may differ from the plots.

    Args:
        folder: Directory used to locate or store artifacts.
        serial: Original NanoTel read number.
        header: Original full read header.
        length: Sequence or coordinate-space length in base pairs.

    Returns:
        Validated saved read sequence, or None when identity or length cannot be verified.
    """
    import gzip
    import re
    if folder is None or serial is None or length is None:
        return None
    folder = Path(folder)
    from dorado_workflow.reports.storage.saved_sources import source_folders
    folder = source_folders(folder.parent).get(folder.name, folder)
    try:
        number = int(serial)
    except (ValueError, TypeError):
        return None
    names = (f'{folder.name}_read{number}', f'read{number}')
    for directory in (folder / 'reads', folder):
        for name in names:
            for suffix in ('.fasta.gz', '.fasta'):
                path = directory / (name + suffix)
                if not path.is_file():
                    continue
                opener = gzip.open if suffix.endswith('.gz') else open
                try:
                    with opener(path, 'rt', encoding='utf-8') as stream:
                        title = stream.readline().strip()
                        sequence = ''.join(line.strip() for line in stream).upper()
                except (OSError, EOFError, UnicodeError):
                    continue
                if (title.startswith('>') and title[1:].split()[0] == header.split()[0]
                        and len(sequence) == length and re.fullmatch('[ACGTRYSWKMBDHVN]+', sequence)):
                    return sequence
    return None


def motif_display_label(hit):
    """Describe observed bases separately from the motif NanoTel searched for.

    Args:
        hit: Exported motif hit with searched motif, role and matched sequence.

    Returns:
        Exact motif label, shared Mismatch category, or explicit partial/missing label.
        The source role and scientific call remain unchanged.
    """
    if hit.get('category') == 'tsq':
        return 'TSQ'
    motif, role = hit['motif'], hit['role']
    observed = hit.get('matched_sequence')
    if not observed:
        return motif + ' (searched motif; sequence unavailable)'
    if len(observed) != len(motif):
        return observed + ' (partial match to ' + motif + ')'
    if observed != motif:
        return 'Mismatch'
    return motif + (' (canonical)' if role == 'canonical' else '')


def read_track_data(read, folder=None):
    """Package exported samples without recalculating densities or telomere calls.

    The optional folder argument is retained for callers; JPEGs are no longer
    duplicated into the dashboard. NanoTel's original plot files stay on disk.
    Internal coordinates are zero-based half-open; window starts are converted
    back to source positions by the browser when drawing the density curve.

    Args:
        read: Imported read record and its available measurements.
        folder: Directory used to locate or store artifacts. Default: None.

    Returns:
        Saved density, motif and alignment track data, or None when unavailable.
    """
    if read is None:
        return None
    result = dict(density={}, motifs=None, intervals={}, alignments=[])
    compact = read.metrics.get('repeat_summary')
    if (compact and compact.status == 'available'
            and compact.value.get('composition_policy') == COMPOSITION_POLICY):
        summary = compact.value
        # The browser draws regions from coordinates, but displays these already
        # validated source counts instead of recomputing composition from them.
        result['repeat_composition'] = dict(start=summary['start']-1, end=summary['end'],
            composition_policy=COMPOSITION_POLICY,
            entries=[dict(label=label, bases=count,
                          color='#b5bdc7' if label == 'Unassigned bases' else
                          '#5F6875' if label.startswith('Overlapping ') else motif_color(label))
                     for label, count in sorted(summary['base_counts'].items(), key=lambda item: (-item[1], item[0]))
                     if count > 0])
    quality = read.metrics.get('mean_read_quality')
    result['mean_read_quality'] = quality.value if quality and quality.status == 'available' else None
    serial, length = read.metrics.get('read_number'), read.metrics.get('read_length')
    result['sequence'] = saved_read_sequence(folder,
        serial.value if serial and serial.status == 'available' else None,
        read.original_id, length.value if length and length.status == 'available' else None)
    for method, call in read.calls.items():
        interval = call.get('interval')
        if interval and interval.status == 'available':
            result['intervals'][method] = [interval.value['start'], interval.value['end']]
    density = read.tracks.get('density')
    if density and density.status == 'available':
        for sample in density.value:
            result['density'].setdefault(sample['method'], []).append(
                [sample['start'], sample['end'], sample['density']])
        for samples in result['density'].values():
            samples.sort(key=lambda sample: sample[0])
    fact = read.tracks.get('motifs')
    result['motifs_by_method'] = {}
    if fact and fact.status == 'available':
        for method in fact.value['methods']:
            groups = {}
            for hit in fact.value['matches']:
                if hit['method'] == method:
                    motif, role = hit['motif'], hit['role']
                    # The source role describes the searched motif, not whether
                    # the observed bases match it exactly. Keep that provenance
                    # while combining imperfect hits into one display category.
                    label = motif_display_label(hit)
                    groups.setdefault((motif, role, label), []).append([hit['start'], hit['end']])
            result['motifs_by_method'][method] = [dict(
                label=label, searched_motif=motif,
                role=role, color=motif_color(label),
                positions=positions) for (motif, role, label), positions in sorted(groups.items())]
        result['motifs'] = result['motifs_by_method'].get('tvr_inclusive')
    if read.metrics.get('tsq_requested') and read.metrics['tsq_requested'].value is True and read.metrics['ordinary_tvr_requested'].value is False:
        if 'tsq_inclusive' not in result['density'] and 'tvr_inclusive' in result['density']:
            result['density']['tsq_inclusive'] = result['density']['tvr_inclusive']
    # Reference mappings are shown as annotations, never projected onto read
    # coordinates without an exported query interval and transformation.
    if read.alignments.status == 'available':
        for record in read.alignments.value:
            alignment = {key: value.value for key, value in record.items()
                if key in ('reference', 'display_reference', 'chromosome', 'arm', 'strand', 'raw', 'normalized',
                           'query_interval', 'query_strand', 'mapq')
                and value.status == 'available'}
            query = record.get('query_interval')
            if query and query.status != 'available':
                alignment['query_interval_reason'] = query.reason
            result['alignments'].append(alignment)
    return result


# Keep browser presentation separate from Python data preparation. The asset is
# embedded in the generated HTML, so the report remains usable offline.
READ_TRACK_SCRIPT = '<script>\n' + (Path(__file__).parents[1] / 'assets' / 'read_density.js').read_text(encoding='utf-8') + '\n</script>'
