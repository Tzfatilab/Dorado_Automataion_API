"""Join exported source records by NanoTel Serial while preserving original IDs."""

from .models import Availability as A, Fact


def assign_display_numbers(barcode):
    """Number the complete detected population in source order, before filtering."""
    def order(read):
        source = read.metrics.get('read_number')
        serial = serial_number(source.value) if source and source.status == A.AVAILABLE else None
        return (serial is None, serial or 0, read.original_id, read.id)

    for number, read in enumerate(sorted(barcode.reads, key=order), 1):
        read.metrics['display_label'] = Fact(A.AVAILABLE, f'Read {number}',
            origin='presentation_aggregate', evidence=read.evidence.copy())


def read_label(read):
    """Use the report number for display; preserve NanoTel Serial for source joins."""
    display = read.metrics.get('display_label')
    if display and display.status == A.AVAILABLE:
        return display.value
    return read.original_id.split()[0]


def serial_number(value):
    try:
        number = float(value)
        return int(number) if number >= 1 and number.is_integer() else None
    except (TypeError, ValueError, OverflowError):
        return None


class ReadIndex:
    def __init__(self, reads):
        self.full, self.tokens, self.serials = {}, {}, {}
        for read in reads:
            self.full.setdefault(read.original_id, []).append(read)
            self.tokens.setdefault(read.original_id.split()[0], []).append(read)
            fact = read.metrics.get('read_number')
            if fact and fact.status == 'available':
                self.serials.setdefault(serial_number(fact.value), []).append(read)

    def find(self, identifier, serial=None):
        identifier = str(identifier or '').strip()
        if not identifier:
            return []
        candidates = self.full.get(identifier, []) or self.tokens.get(identifier.split()[0], [])
        number = serial_number(serial)
        if number is not None:
            allowed = {read.id for read in self.serials.get(number, [])}
            candidates = [read for read in candidates if read.id in allowed]
        return candidates
