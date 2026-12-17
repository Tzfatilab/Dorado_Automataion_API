"""Compact per-read motif aggregates, independent of later filter membership."""
import json
from collections import Counter
from .models import Availability as A, Fact, unavailable
from ..reads.density import motif_display_label
from ..barcode.repeats import motif_base_counts, motif_hit_priority, select_whole_tvr_hits, COMPOSITION_POLICY


def summarize_tracks(read):
    track = read.tracks.get('motifs')
    interval = read.calls.get('tvr_inclusive', {}).get('interval')
    if not track or track.status != A.AVAILABLE or not interval or interval.status != A.AVAILABLE:
        return None
    if 'tvr_inclusive' not in track.value.get('methods', []):
        return None
    start, end = interval.value['start'], interval.value['end']
    hits = [h for h in track.value['matches'] if h['method'] == 'tvr_inclusive'
            and h['end'] > start and h['start'] < end]
    pattern = read.metrics.get('tsq_pattern')
    hits = select_whole_tvr_hits(start, end, hits, pattern.value if pattern and pattern.status == A.AVAILABLE else 'AACCGC')
    priorities = [motif_hit_priority(hit, motif_display_label(hit)) for hit in hits]
    return dict(schema_version=1, method='tvr_inclusive', composition_policy=COMPOSITION_POLICY,
        start=start+1, end=end,
        base_counts=dict(motif_base_counts(start, end, ((motif_display_label(h), h['start'], h['end']) for h in hits), hit_priorities=priorities)),
        match_counts=dict(Counter(motif_display_label(h) for h in hits)),
        tvr_motifs=dict(Counter(h['motif'] for h in hits if h['role'] == 'tvr')))




def exclusive_repeat_content(summary):
    """Read-card/table percentages from the same exclusive partition as the pie.

    Equal-length TVR ambiguity still establishes variant coverage, so it belongs
    to TVR content without selecting a particular motif. TSQ remains separate.
    """
    if not summary or summary.get('composition_policy') != COMPOSITION_POLICY:
        return {}
    counts = summary['base_counts']
    total = sum(counts.values())
    if not total:
        return {}
    variant_labels = set(summary['tvr_motifs']) - {'TSQ'}
    canonical = sum(count for label, count in counts.items() if label.endswith(' (canonical)'))
    tvr = sum(count for label, count in counts.items()
              if label != 'TSQ' and (label in variant_labels
                  or label == 'Overlapping TVRs (equal length)'
                  or any(label.endswith(' (partial match to ' + motif + ')') for motif in variant_labels)))
    tsq = counts.get('TSQ', 0)
    return dict(canonical=100 * canonical / total, tvr=100 * tvr / total, tvr_bp=tvr,
                tsq=100 * tsq / total, tsq_bp=tsq)


def summarize_mismatch_tracks(read):
    """Collapse saved Full-mode hits with the same rules as NanoTel Summary."""
    track = read.tracks.get('motifs')
    interval = read.calls.get('mismatch', {}).get('interval')
    if (not track or track.status != A.AVAILABLE or 'mismatch' not in track.value.get('methods', [])
            or not interval or interval.status != A.AVAILABLE):
        return None
    start, end = interval.value['start'], interval.value['end']
    spans, found, matches = [], set(), Counter()
    for hit in track.value['matches']:
        if (hit['method'] != 'mismatch' or hit['role'] != 'canonical'
                or hit['end'] <= start or hit['start'] >= end):
            continue
        motif, observed = hit.get('motif'), hit.get('matched_sequence')
        if not isinstance(motif, str) or not isinstance(observed, str) or not observed:
            return None
        # Clipping is not evidence of a mismatch; preserve its separate category.
        full_match = len(motif) == len(observed)
        variant = full_match and observed != motif
        label = 'Mismatch' if variant else 'Canonical'
        spans.append((label, hit['start'], hit['end']))
        matches[label] += 1
        if variant:
            found.add(observed)
    return dict(schema_version=1, method='mismatch', start=start+1, end=end,
        base_counts=dict(motif_base_counts(start, end, spans, priority_label='Canonical')), match_counts=dict(matches),
        mismatch_motifs=dict.fromkeys(found, 1))


def validate_summary(data, read, method='tvr_inclusive'):
    interval = read.calls.get(method, {}).get('interval')
    if (not isinstance(data, dict) or data.get('schema_version') != 1
            or data.get('method') != method or not interval or interval.status != A.AVAILABLE
            or (data.get('start'), data.get('end')) != (interval.value['start']+1, interval.value['end'])):
        raise ValueError('incompatible repeat-summary interval')
    motif_key = 'mismatch_motifs' if method == 'mismatch' else 'tvr_motifs'
    for key in ('base_counts', 'match_counts', motif_key):
        if data.get(key) == []:
            data[key] = {}  # R serializes an empty named list as an empty array.
        if not isinstance(data.get(key), dict) or any(not isinstance(k, str) or type(v) is not int or v < 0 for k, v in data[key].items()):
            raise ValueError('invalid motif summary counts')
    if method == 'mismatch':
        # Older compact summaries partitioned boundary clips/overlap separately.
        # In canonical-only searches these are canonical coverage, counted once.
        for key in ('base_counts', 'match_counts'):
            normalized = Counter()
            for label, count in data[key].items():
                if label in ('Canonical', 'Partial canonical matches', 'Overlapping motifs') or label.endswith(' (canonical)'):
                    label = 'Canonical'
                elif label not in ('Mismatch', 'Unassigned bases'):
                    raise ValueError('unknown canonical-only composition category')
                normalized[label] += count
            data[key] = dict(normalized)
    pattern = read.metrics.get('tsq_pattern')
    if method == 'tvr_inclusive' and pattern and pattern.status == A.AVAILABLE:
        for key in ('base_counts', 'match_counts'):
            if pattern.value in data[key]:
                data[key]['TSQ'] = data[key].get('TSQ', 0) + data[key].pop(pattern.value)
    if sum(data['base_counts'].values()) != data['end']-data['start']+1:
        raise ValueError('motif summary base counts disagree with interval')
    return data


def prepare_repeat_summaries(importer, barcode):
    summary_only = importer.metadata.get('stages', {}).get('summary_only') is True
    table = importer.saved_statistics.get('Read repeat summaries')
    saved = {}
    if table:
        for row, ev in table[1]:
            if row['barcode'] == barcode.label:
                saved.setdefault(row['read_id'], []).append((int(row['Part']), row['Value'], ev))
    for read in barcode.reads:
        exported = read.metrics.get('_repeat_summary_export')
        data, evidence = None, []
        try:
            # Current NanoTel exports one authoritative composition in both
            # modes. Rebuild only legacy summaries whose policy predates it.
            if exported and exported.status == A.AVAILABLE:
                data, evidence = json.loads(exported.value), exported.evidence
            elif read.id in saved:
                parts = sorted(saved[read.id])
                if [i for i, _, _ in parts] != list(range(1, len(parts)+1)):
                    raise ValueError('duplicate or missing repeat-summary chunks')
                data, evidence = json.loads(''.join(v for _, v, _ in parts)), [parts[0][2]]
            if not isinstance(data, dict) or data.get('composition_policy') != COMPOSITION_POLICY:
                legacy = summarize_tracks(read)
                if legacy is not None:
                    data, evidence = legacy, read.tracks['motifs'].evidence
                elif data is not None or any(
                        read.metrics.get(field) and read.metrics[field].status == A.AVAILABLE
                        for field in ('canonical_pct', 'tvr_pct', 'tsq_pct')):
                    data = None
                    reason = 'Current motif priority requires match coordinates or a new NanoTel repeat summary'
                    read.metrics['repeat_summary'] = unavailable(reason)
                    for field in ('canonical_pct', 'tvr_pct', 'tvr_bp', 'tsq_pct', 'tsq_bp', 'repeat_unassigned_bp', 'repeat_overlap_bp'):
                        read.metrics[field] = unavailable(reason)
            if data is not None:
                read.metrics['repeat_summary'] = Fact(A.AVAILABLE, validate_summary(data, read), evidence=evidence)
        except (ValueError, TypeError, KeyError) as exc:
            read.metrics['repeat_summary'] = unavailable('Invalid compact motif summary', A.INVALID)
            barcode.warnings.append(f'{read.original_id}: {exc}')
        summary = read.metrics.get('repeat_summary')
        if summary and summary.status == A.AVAILABLE:
            # Cards, tables and barcode statistics share the same source counts;
            # legacy union-coverage imports must not override this partition.
            fields = {'canonical': 'canonical_pct', 'tvr': 'tvr_pct', 'tsq': 'tsq_pct',
                      'tvr_bp': 'tvr_bp', 'tsq_bp': 'tsq_bp'}
            content = exclusive_repeat_content(summary.value)
            for field, value in content.items():
                read.metrics[fields[field]] = Fact(A.AVAILABLE, value,
                    unit='bp' if field.endswith('_bp') else '%',
                    population=COMPOSITION_POLICY, evidence=summary.evidence)
            if content:
                counts = summary.value['base_counts']
                for field, value in [('repeat_unassigned_bp', counts.get('Unassigned bases', 0)),
                                     ('repeat_overlap_bp', sum(value for label, value in counts.items() if label.startswith('Overlapping ')))]:
                    read.metrics[field] = Fact(A.AVAILABLE, value, unit='bp',
                        population=COMPOSITION_POLICY, evidence=summary.evidence)
        mismatch = read.metrics.get('_mismatch_summary_export')
        try:
            compact = None
            if mismatch and mismatch.status == A.AVAILABLE:
                compact, evidence = json.loads(mismatch.value), mismatch.evidence
            elif summary_only:
                compact = summarize_mismatch_tracks(read)
                evidence = read.tracks['motifs'].evidence if compact is not None else []
            if compact is not None:
                read.metrics['mismatch_summary'] = Fact(A.AVAILABLE,
                    validate_summary(compact, read, 'mismatch'), evidence=evidence)
        except (ValueError, TypeError, KeyError) as exc:
            read.metrics['mismatch_summary'] = unavailable('Invalid compact mismatch summary', A.INVALID)
            barcode.warnings.append(f'{read.original_id}: {exc}')
        if summary_only:
            read.tracks['motifs'] = unavailable('Summary mode retains motif aggregates, without match coordinates', A.NOT_REQUESTED)
