"""Assign reported bases without changing raw searches or telomere calls."""
from bisect import bisect_right


CLASSIFICATION = 'exact_canonical_then_exact_variants_then_mismatch_v1'


def union_ranges(ranges):
    merged = []
    for a, b in sorted(ranges):
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def classified_hits(hits, tsq_pattern):
    """Subtract higher-priority bases, retaining source identity for fragments.

    Exact canonical > exact TSQ > other exact TVRs > imperfect canonical.
    TSQ/TVR separation preserves the existing TSQ tie rule. Different TVRs at
    the same priority remain ambiguous. Methods are classified independently.
    """
    methods = {}
    for i, original in enumerate(hits):
        hit = dict(original)
        hit.setdefault('report_match_id', i)
        exact = hit.get('matched_sequence') == hit['motif']
        priority = (0 if hit['role'] == 'canonical' and exact else
                    1 if hit['role'] == 'tvr' and hit['motif'] == tsq_pattern else
                    2 if hit['role'] == 'tvr' else 3)
        methods.setdefault(hit['method'], {}).setdefault(priority, []).append(hit)
    result = []
    for tiers in methods.values():
        occupied = []
        for priority in sorted(tiers):
            ends = [b for _, b in occupied]
            for hit in tiers[priority]:
                a, end = hit['start'], hit['end']
                # Jump directly to potentially intersecting higher-priority spans.
                i = bisect_right(ends, a)
                while i < len(occupied) and occupied[i][0] < end:
                    lo, hi = occupied[i]
                    if lo > a:
                        result.append(dict(hit, start=a, end=min(lo, end)))
                    a = max(a, hi)
                    if a >= end:
                        break
                    i += 1
                if a < end:
                    result.append(dict(hit, start=a, end=end))
            occupied = union_ranges(occupied + [(h['start'], h['end']) for h in tiers[priority]])
    return result
