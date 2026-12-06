"""Adapters for existing NanoTel CSVs and nanotel_summary.xlsx.

    Never scan sequences, apply thresholds, select a preferred call, or classify
    absent records as failed. Ambiguous joins remain visible as warnings.
"""
import csv
import gzip
import fnmatch
import hashlib
import json
import math
import io
from contextlib import ExitStack, contextmanager
import zipfile
from pathlib import Path
import re

from openpyxl import load_workbook

from dorado_workflow.reports.exports.workbook import barcode_from_summary_filename
from ..shared.mapping_labels import annotate_alignment
from .coordinates import normalize_interval
from .identities import ReadIndex, serial_number
from .supplementary import import_statistics, chromosome_fact, detected_chromosomes
from .models import (Availability as A, Barcode, Evidence, Fact, Read, Run,
                     Source, safe_id, unavailable, validate)


class ResultImporter:
    def __init__(self, root, metadata_path=None, progress=None):
        # Resolve the selected results root once; all discovery and provenance paths
        # are relative to this directory. Explicit metadata can override saved settings.
        """Initialize the instance and its dependencies.

        Args:
            root: Root directory or root data object for this operation.
            metadata_path: Metadata path. Default: None.

        Returns:
            None; initializes the instance.
        """
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError("Results directory does not exist")
        self.sources = {}
        self.progress = progress or (lambda message: None)
        self._archives = {}
        self._archive_stack = ExitStack()
        self._source_digests = {}
        self._track_store = None
        self.warnings = []
        self.metadata = {}
        self.saved_statistics = {}
        self.meta_evidence = []
        # The persisted R configuration describes what was requested for this run.
        saved_config = self.root / "reports/r_pipeline_config.json"
        if saved_config.is_file():
            saved = json.loads(saved_config.read_text(encoding="utf-8-sig"))
            self.metadata = {"settings": saved, "stages": {}}
            if isinstance(saved.get('organism'), str):
                self.metadata['organism'] = saved['organism']
            for stage, key in (("mapping", "run_mapping_analysis"), ("methylation", "run_methylation_analysis")):
                if type(saved.get(key)) is bool:
                    self.metadata["stages"][stage] = saved[key]
            summary_only = saved.get("nanotel_analysis", {}).get("summary_only")
            if type(summary_only) is bool:
                self.metadata["stages"]["summary_only"] = summary_only
            self.meta_evidence.append(Evidence(self.source(saved_config, "json").id))
        detection_snapshot = self.root / 'reports/nanotel_source_settings.json'
        if detection_snapshot.is_file():
            detection = json.loads(detection_snapshot.read_text(encoding='utf-8-sig'))
            if detection.get('organism') and not self.metadata.get('organism'):
                self.metadata['organism'] = detection['organism']
            settings = self.metadata.setdefault('settings', {})
            if detection.get('reference_name'):
                settings.setdefault('reference_name', detection['reference_name'])
            if detection.get('nanotel_analysis'):
                settings.setdefault('nanotel_analysis', detection['nanotel_analysis'])
            self.meta_evidence.append(Evidence(self.source(detection_snapshot, 'json').id))
        # An explicit snapshot is authoritative, but its types and coordinate
        # convention must be validated before downstream adapters use it.
        if metadata_path:
            path = Path(metadata_path).resolve()
            supplied = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(supplied, dict):
                raise ValueError("Metadata must be an object")
            self.metadata.update(supplied)
            if "settings" in self.metadata and not isinstance(self.metadata["settings"], dict):
                raise ValueError("Metadata settings must be an object")
            if "organism" in self.metadata and not isinstance(self.metadata["organism"], str):
                raise ValueError("Metadata organism must be text")
            stages = self.metadata.get("stages", {})
            if not isinstance(stages, dict) or any(type(v) is not bool for v in stages.values()):
                raise ValueError("Metadata stages must contain booleans")
            convention = self.metadata.get("mapping_coordinate_convention", "unknown")
            if convention not in {"unknown", "one_based_inclusive", "zero_based_half_open"}:
                raise ValueError("Unsupported mapping coordinate convention")
            self.meta_evidence.append(Evidence(self.source(path, "json").id))

    def source(self, path, fmt, sheet=None):
        # Register an artifact once per path/sheet identity. SHA-256 records the exact
        # bytes read; separate workbook sheets keep distinct source IDs.
        """Registered Source record with stable identity and file digest.

        Args:
            path: File or directory path.
            fmt: Source artifact format, such as CSV, XLSX or JSON.
            sheet: Worksheet or worksheet name. Default: None.

        Returns:
            Registered Source record with stable identity and file digest.
        """
        from ..storage.saved_sources import ArchivedDetail
        if isinstance(path, ArchivedDetail):
            label = path.archive.as_posix() + "!/" + path.member
        else:
            path = Path(path)
            label = path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else path.as_posix()
        key = safe_id("s", label, sheet or "")
        if key not in self.sources:
            # Workbook sheets have distinct provenance IDs but share file bytes.
            if path not in self._source_digests:
                digest = hashlib.sha256()
                with self._open_binary(path) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(chunk)
                self._source_digests[path] = digest.hexdigest()
            digest = self._source_digests[path]
            self.sources[key] = Source(key, label, digest, fmt, sheet)
        return self.sources[key]

    def files(self, pattern):
        # A previously generated report is never an input to its next build.
        # Discover matching artifacts in deterministic order. The report directory
        # is excluded so generated files do not become scientific inputs.
        # Cache discovery once instead of rescanning large read/plot folders
        # for every barcode and every detail adapter.
        """Deterministically ordered source paths matching the filename pattern.

        Args:
            pattern: Filename pattern or recorded search motif for this operation.

        Returns:
            Deterministically ordered source paths matching the filename pattern.
        """
        if not hasattr(self, "_file_index"):
            from dorado_workflow.utils.source_discovery import source_files
            self._file_index = sorted((p for p in source_files(self.root)
                if "report" not in p.relative_to(self.root).parts and p.is_file()), key=str)
            # Native ZIP members are read lazily. In particular Summary must
            # not extract gigabytes of density/motif files merely to find tables.
            from ..storage.saved_sources import ArchivedDetail
            from ..storage.archive import member_path
            native = {(p.parent, p.name) for p in self._file_index}
            for archive in source_files(self.root, 'report_details.zip'):
                with zipfile.ZipFile(archive) as book:
                    names = book.namelist()
                    if len(names) != len(set(names)):
                        raise ValueError('Duplicate native detail archive members')
                    for info in book.infolist():
                        member_path(archive.parent / 'report_details', info.filename)
                        item = ArchivedDetail(archive, info.filename)
                        if not info.is_dir() and (item.parent, item.name) not in native:
                            self._file_index.append(item)
            from ..storage.saved_sources import referenced_details
            local_details = {(p.parent.parent.name, p.name) for p in self._file_index
                             if p.parent.name == "report_details"}
            for label, path in referenced_details(self.root / "nanotel"):
                if (label, path.name) not in local_details:
                    self._file_index.append(path)
        return [p for p in self._file_index if fnmatch.fnmatch(p.name, pattern)]

    def close(self):
        """Close cached read-only archives after import, including failure paths."""
        self._archive_stack.close()
        self._archives.clear()
        if self._track_store is not None:
            self._track_store.close()
            self._track_store = None

    @contextmanager
    def _open_binary(self, path):
        from ..storage.saved_sources import ArchivedDetail
        if isinstance(path, ArchivedDetail):
            if path.archive not in self._archives:
                self._archives[path.archive] = self._archive_stack.enter_context(zipfile.ZipFile(path.archive))
            with self._archives[path.archive].open(path.member) as stream:
                yield stream
        else:
            with Path(path).open('rb') as stream:
                yield stream

    def csv_table(self, path, stream=False):
        # Read a header-based table with UTF-8 BOM support. Evidence row numbers
        # start at 2 because row 1 is the CSV header; malformed tables raise errors.
        """Tuple of column names, rows with Evidence, and the registered Source.

        Args:
            path: File or directory path.

        Returns:
            Tuple of column names, rows with Evidence, and the registered Source.
        """
        source = self.source(path, "csv")
        def records():
            with ExitStack() as stack:
                binary = stack.enter_context(self._open_binary(path))
                if path.name.endswith('.gz'):
                    binary = stack.enter_context(gzip.GzipFile(fileobj=binary))
                handle = stack.enter_context(io.TextIOWrapper(binary, encoding='utf-8-sig', newline=''))
                reader = csv.DictReader(handle)
                headers = reader.fieldnames or []
                if len(headers) != len(set(headers)) or not headers:
                    raise ValueError(f"Invalid/duplicate CSV columns: {path.name}")
                yield headers
                for number, row in enumerate(reader, 2):
                    if None in row:
                        raise ValueError(f"Extra CSV columns: {path.name}:{number}")
                    yield row, Evidence(source.id, number)
        rows = records()
        headers = next(rows)
        return headers, rows if stream else list(rows), source

    def detail_table(self, path):
        """Expand version-2 identities/method aliases without recalculating hits.

        Args:
            path: File or directory path.

        Returns:
            Tuple of headers, identity-expanded detail rows with Evidence, and Source.
        """
        headers, rows, source = self.csv_table(path, stream=True)
        if "schema_version" not in headers:
            match = re.search(r'(?:^|_)read(\d+)_', path.name)
            if match:
                rows = ((dict(row, Serial=row.get('Serial') or match[1]), ev) for row, ev in rows)
            return headers, rows, source
        # Index lives beside the batch and stores each full FASTQ header once.
        stem = path.name.rsplit("_", 1)[0]
        index_path = path.with_name(stem + "_index.csv.gz")
        # A newer loose batch can share its unchanged identity index with ZIP.
        index_path = next((p for p in self.files(stem + "_index.csv.gz")
                           if p.parent == path.parent), index_path)
        _, identities, _ = self.csv_table(index_path)
        lookup = {}
        for entry, ev in identities:
            key = entry.get("read_key")
            if entry.get("schema_version") != "2" or not key or not entry.get("read_id") or key in lookup:
                raise ValueError(f"Invalid/duplicate compact read index: {index_path.name}")
            lookup[key] = entry["read_id"]
        def expanded():
            for row, ev in rows:
                if row.get("schema_version") != "2" or row.get("read_id") not in lookup:
                    raise ValueError(f"Unsupported compact detail identity/schema: {path.name}")
                methods = row.get("method", "").split("|")
                if len(set(methods)) != len(methods) or not set(methods) <= {"exact", "mismatch", "tvr_inclusive", "tvr_only", "tsq_inclusive"}:
                    raise ValueError(f"Invalid compact method aliases: {path.name}")
                for method in methods:
                    yield dict(row, Serial=row["read_id"], read_id=lookup[row["read_id"]], method=method), ev
        return headers, expanded(), source

    def workbook_tables(self, path):
        # Read only recognized summary sheets, using stored cell values rather than
        # evaluating Excel formulas. Always close the workbook, including on errors.
        """Recognized workbook tables keyed by source-sheet name.

        Args:
            path: File or directory path.

        Returns:
            Recognized workbook tables keyed by source-sheet name.
        """
        workbook = load_workbook(path, read_only=True, data_only=True)
        tables = {}
        try:
            retained_sources = any(s.title.startswith('_source_') for s in workbook)
            for sheet in workbook:
                if retained_sources and not sheet.title.startswith('_source_'):
                    continue
                name = sheet.title.removeprefix('_source_')
                if name not in {"NanoTel Statistics", "NanoTel analysis facts", "KM by barcode", "KM run statistics", "Run metadata", "Barcode source counts", "Read mappings", "Barcode figures", "Read motifs", "Read repeat summaries"} and not re.fullmatch(r"(?:(?:filtered|final|audit|km)_)?barcode\d+", name):
                    continue
                source = self.source(path, "xlsx", sheet.title)
                iterator = iter(sheet.iter_rows(values_only=True))
                headers = list(next(iterator, ()))
                if not headers or any(not isinstance(h, str) for h in headers) or len(headers) != len(set(headers)):
                    raise ValueError(f"Invalid workbook columns: {sheet.title}")
                # New workbooks contain presentation tables only. They are not
                # raw NanoTel inputs even if their sheet is named barcodeXX.
                if re.fullmatch(r'barcode[0-9]+', name) and 'sequence_ID' not in headers:
                    continue
                rows = [(dict(zip(headers, values)), Evidence(source.id, number))
                        for number, values in enumerate(iterator, 2) if any(v is not None for v in values)]
                tables[name] = (headers, rows, source)
        finally:
            workbook.close()
        return tables

    def unavailable_stage(self, stage, reason):
        # Distinguish a disabled stage from a requested-but-missing export. If the
        # request status itself is unknown, record not_exported instead of guessing.
        """Fact distinguishing a disabled stage from a missing or unexported result.

        Args:
            stage: Analysis stage whose availability is being reported.
            reason: Explanation attached to unavailable data or a failure.

        Returns:
            Fact distinguishing a disabled stage from a missing or unexported result.
        """
        requested = self.metadata.get("stages", {}).get(stage)
        status = A.NOT_REQUESTED if requested is False else A.MISSING if requested is True else A.NOT_EXPORTED
        return unavailable(reason, status)

    def motif_details(self, barcode):
        """Read preserved R search hits, never search sequences or call regions.

        Args:
            barcode: Imported Barcode record containing reads, metrics and evidence.

        Returns:
            None.
        """
        if (self.metadata.get('stages', {}).get('summary_only') is True
                and barcode.reads and all(r.metrics.get('_repeat_summary_export') is not None for r in barcode.reads)):
            return
        # Join preserved search hits to one unambiguous full read ID within a barcode.
        # Completion markers distinguish a valid zero-match search from absent data.
        # Invalid or incomplete exports invalidate the track rather than showing partial hits.
        paths = [p for p in self.files("*read*_motifs.csv") + self.files("*read*_motifs.csv.gz")
                 if p.parent.name == "report_details" and
                 (p.name.startswith(f"{barcode.label}_read") or
                  (re.fullmatch(r"read\d+_motifs\.csv", p.name) and
                   p.parent.parent.name.lower() == barcode.label.lower()))]
        # Completed barcode batches supersede legacy per-read exports. Importing
        # both would duplicate every source observation after a resumed run.
        compact = [p for p in paths if p.name == f"{barcode.label}_reads_motifs.csv.gz"]
        batched = compact or [p for p in paths if p.name == f"{barcode.label}_reads_motifs.csv"]
        if batched:
            paths = batched
        index = ReadIndex(barcode.reads)
        records, completed, invalid, evidence = {}, {}, set(), {}
        for path in paths:
            _, rows, source = self.detail_table(path)
            recovery_path = path.parent / "motif_recovery.json"
            recovery = Evidence(self.source(recovery_path, "json").id) if recovery_path.is_file() else None
            for row, ev in rows:
                targets = index.find(row.get("read_id"), row.get("Serial"))
                if (self.metadata.get('stages', {}).get('summary_only') is True and len(targets) == 1
                        and targets[0].metrics.get('_repeat_summary_export') is not None):
                    continue
                if len(targets) != 1:
                    barcode.warnings.append(f"{path.name}: unmatched or ambiguous motif read ID")
                    continue
                read = targets[0]
                method = row.get("method")
                evidence.setdefault(read.id, []).append(ev)
                if recovery and recovery not in evidence[read.id]:
                    evidence[read.id].append(recovery)
                if (method not in read.calls or row.get("convention") != "one_based_inclusive"
                        or row.get("space") != "nanotel_analyzed_read"):
                    invalid.add(read.id); continue
                # A repeated completion marker suggests duplicated exports; do not
                # combine them and accidentally double the match population.
                if row.get("record_type") == "search_complete":
                    methods = completed.setdefault(read.id, set())
                    if method in methods:
                        invalid.add(read.id)
                    methods.add(method)
                    continue
                interval = normalize_interval(row.get("start"), row.get("end"),
                    convention=row.get("convention"), space=row.get("space"), evidence=[ev],
                    length=read.metrics["read_length"].value)["normalized"]
                motif, matched = row.get("motif", ""), row.get("matched_sequence", "")
                allowance = row.get("max_mismatch")
                if (row.get("record_type") != "match" or interval.status != A.AVAILABLE
                        or row.get("role") not in {"canonical", "tvr"}
                        or not re.fullmatch(r"[ACGTWSMKRYBDHVN]+", motif)
                        or not re.fullmatch(r"[ACGTWSMKRYBDHVN]+", matched)
                        or allowance not in {"0", "1"}
                        or len(matched) != interval.value["end"] - interval.value["start"]):
                    invalid.add(read.id); continue
                records.setdefault(read.id, []).append(dict(method=method, motif=motif,
                    matched_sequence=matched, role=row["role"], max_mismatch=int(allowance),
                    start=interval.value["start"], end=interval.value["end"]))
        for read in barcode.reads:
            if read.id not in evidence:
                continue
            hits = records.get(read.id, [])
            methods = completed.get(read.id, set())
            if read.id in invalid or not methods or any(h["method"] not in methods for h in hits):
                read.tracks["motifs"] = unavailable("Invalid or incomplete motif export", A.INVALID)
            else:
                read.tracks["motifs"] = Fact(A.AVAILABLE,
                    {"methods": sorted(methods), "matches": hits}, evidence=evidence[read.id])
                read.evidence.extend(Evidence(sid) for sid in {e.source_id for e in evidence[read.id]})

    def density_details(self, barcode):
        """Import exported plot samples; never reconstruct density from sequence.

        Args:
            barcode: Imported Barcode record containing reads, metrics and evidence.

        Returns:
            None.
        """
        if self.metadata.get('stages', {}).get('summary_only') is True:
            return
        # Import existing window densities without recomputing them from sequence.
        # Each method retains its own samples; invalid coordinates, fractions or duplicate
        # window starts invalidate the entire affected read track.
        # Parallel R workers may not inherit the global barcode filename prefix.
        # In that case the enclosing barcode directory supplies the identity.
        paths = [p for p in self.files("*read*_density.csv") + self.files("*read*_density.csv.gz")
                 if p.parent.name == "report_details" and
                 (p.name.startswith(f"{barcode.label}_read") or
                  (re.fullmatch(r"read\d+_density\.csv", p.name) and
                   p.parent.parent.name.lower() == barcode.label.lower()))]
        # Completed barcode batches supersede legacy per-read exports. Importing
        # both would duplicate every source observation after a resumed run.
        compact = [p for p in paths if p.name == f"{barcode.label}_reads_density.csv.gz"]
        batched = compact or [p for p in paths if p.name == f"{barcode.label}_reads_density.csv"]
        if batched:
            paths = batched
        index = ReadIndex(barcode.reads)
        collected, invalid = {}, set()
        for path in paths:
            _, rows, source = self.detail_table(path)
            for row, ev in rows:
                targets = index.find(row.get("read_id"), row.get("Serial"))
                if len(targets) != 1:
                    barcode.warnings.append(f"{path.name}: density read ID unmatched or ambiguous")
                    continue
                read = targets[0]
                interval = normalize_interval(row.get("start"), row.get("end"),
                    convention=row.get("convention"), space=row.get("space"), evidence=[ev])["normalized"]
                density = number(row, "density", ev, maximum=1)
                method = row.get("method")
                if (interval.status != A.AVAILABLE or density.status != A.AVAILABLE
                        or row.get("space") != "nanotel_analyzed_read"
                        or method not in read.calls
                        or (read.metrics["read_length"].status == A.AVAILABLE
                            and interval.value["end"] > read.metrics["read_length"].value)):
                    invalid.add(read.id)
                    continue
                collected.setdefault(read.id, []).append(({
                    "method": method, "start": interval.value["start"],
                    "end": interval.value["end"], "density": density.value}, ev))
        for read in barcode.reads:
            samples = collected.get(read.id, [])
            seen = set()
            for sample, _ in samples:
                key = (sample["method"], sample["start"])
                if key in seen:
                    invalid.add(read.id)
                seen.add(key)
            if read.id in invalid:
                read.tracks["density"] = unavailable("Invalid or duplicate exported density samples", A.INVALID)
            elif samples:
                read.tracks["density"] = Fact(A.AVAILABLE,
                    sorted([s for s, _ in samples], key=lambda s: (s["method"], s["start"])),
                    unit="fraction", evidence=[e for _, e in samples])
                read.evidence.extend(Evidence(sid) for sid in {e.source_id for _, e in samples})

    def run(self):
        # Assemble source tables first, then barcode/read models, and finally run metadata.
        # CSV sources take precedence over workbook fallbacks. Detail adapters enrich
        # existing reads; they do not run telomere detection or scientific filtering.
        """Assemble a run model from saved tables, read details and metadata.

        Inputs:
            None; uses instance state.

        Returns:
            Run instance.
        """
        raw, filtered, stats = {}, {}, None
        for pattern, target in (("barcode*_summary.csv", raw), ("filtered_summary*.csv", filtered)):
            for path in self.files(pattern):
                # NanoTel's filtered_sorted summary describes another population;
                # it is neither a raw summary nor the R post-analysis table.
                if target is raw and not re.fullmatch(r"barcode\d+_summary\.csv", path.name, re.IGNORECASE):
                    continue
                barcode = barcode_from_summary_filename(path.name)
                if barcode is None:
                    self.warnings.append(f"Unrecognized barcode filename: {path.name}")
                    continue
                if barcode in target:
                    raise ValueError(f"Ambiguous duplicate summary for {barcode}")
                target[barcode] = self.csv_table(path)
        stat_paths = self.files("nanotel_summary_statistics.csv")
        if len(stat_paths) > 1:
            raise ValueError("Ambiguous run statistics CSVs")
        if stat_paths:
            stats = self.csv_table(stat_paths[0])
        # Excel is a fallback for pipeline runs that removed their summary CSVs.
        # setdefault below keeps any already-loaded CSV authoritative.
        # The completed unified workbook supersedes an earlier Summary/staging
        # workbook, including source tables retained during final cleanup.
        workbooks = self.files('nanotel_results.xlsx') + self.files('nanotel_summary.xlsx')
        if workbooks:
            tables = {}
            for workbook_path in workbooks:
                for name, table in self.workbook_tables(workbook_path).items():
                    tables.setdefault(name, table)
            self.saved_statistics = tables
            metadata_table = tables.get('Run metadata')
            if metadata_table:
                restored = {}
                for key in ('organism','settings','stages'):
                    parts = [(r.get('Part'),r.get('Value')) for r,_ in metadata_table[1] if r.get('Field')==key]
                    parts.sort(key=lambda p: p[0] if isinstance(p[0],int) else -1)
                    if [p[0] for p in parts] != list(range(1,len(parts)+1)) or not parts:
                        continue
                    try:
                        restored[key] = json.loads(''.join(p[1] for p in parts))
                    except (ValueError,TypeError):
                        self.warnings.append(f'Invalid saved workbook metadata: {key}')
                if isinstance(restored.get('settings'),dict):
                    self.metadata.setdefault('settings',restored['settings'])
                if isinstance(restored.get('organism'),str):
                    self.metadata.setdefault('organism',restored['organism'])
                if isinstance(restored.get('stages'),dict):
                    stages={k:v for k,v in restored['stages'].items() if type(v) is bool}
                    self.metadata['stages']={**stages,**self.metadata.get('stages',{})}
                self.meta_evidence.append(Evidence(metadata_table[2].id))
            stats = stats or tables.get("NanoTel Statistics")
            for name, table in tables.items():
                if name.startswith("filtered_"):
                    filtered.setdefault(name[len("filtered_"):], table)
                elif name.startswith("barcode"):
                    if name in raw:
                        self.warnings.append(f"{name}: CSV is authoritative; workbook duplicate was not imported")
                    raw.setdefault(name, table)

        if 'NanoTel analysis facts' not in self.saved_statistics:
            from ..storage.analysis_metadata import analysis_rows, HEADERS
            restored_analysis = analysis_rows(self.root, include_native=False)
            if restored_analysis:
                entries = []
                for row, path, sheet in restored_analysis:
                    source = self.source(path, 'xlsx', sheet)
                    entries.append((row, Evidence(source.id)))
                self.saved_statistics['NanoTel analysis facts'] = (HEADERS, entries, None)

        stat_rows = {}
        if stats:
            for row, ev in stats[1]:
                label = str(row.get("barcode") or "")
                barcode = barcode_from_summary_filename(label)
                if not barcode:
                    self.warnings.append(f"Unrecognized statistics barcode: {label}")
                    continue
                if barcode in stat_rows:
                    raise ValueError(f"Duplicate statistics for {barcode}")
                stat_rows[barcode] = (row, ev)

        self.mapping_paths = self.files("mapped*.csv")
        barcodes = []
        barcode_labels = sorted(set(raw) | set(filtered) | set(stat_rows))
        for index, label in enumerate(barcode_labels):
            self.progress(f"Dashboard: barcode loading {index}/{len(barcode_labels)} ({label})")
            b = Barcode(safe_id("b", label), label)
            table = raw.get(label) or filtered.get(label)
            if table:
                population = "detected_summary_records" if label in raw else "filtered_summary_records"
                b.evidence.append(Evidence(table[2].id))
                if not any(key in table[0] for key in ("sequence_ID", "read_id")):
                    raise ValueError(f"Missing read ID column for {label}")
                counts = {}
                for row, ev in table[1]:
                    read_id = identity(row)
                    if not read_id:
                        b.warnings.append(f"Skipped row {ev.row}: missing read identifier")
                        continue
                    # Preserve duplicate rows independently; later joins must not
                    # attach one mapping/detail record to multiple molecules.
                    ordinal = counts.get(read_id, 0)
                    counts[read_id] = ordinal + 1
                    read = self.read(row, ev, b.id, ordinal)
                    if population == "filtered_summary_records":
                        read.filtering = Fact(A.AVAILABLE, "present_in_filtered_output", evidence=[ev])
                    b.reads.append(read)
                duplicates = {name for name, count in counts.items() if count > 1}
                duplicate_ordinals, first_labels = {}, {}
                for read in b.reads:
                    if read.original_id in duplicates:
                        source_serial = read.metrics.get('read_number')
                        base = first_labels.setdefault(read.original_id,
                            f'Read {int(source_serial.value)}' if source_serial and source_serial.status == A.AVAILABLE
                            else read.original_id.split()[0])
                        occurrence = duplicate_ordinals.get(read.original_id, 0) + 1
                        duplicate_ordinals[read.original_id] = occurrence
                        read.metrics['display_label'] = Fact(A.AVAILABLE, f'{base}_{occurrence}',
                            origin='presentation_aggregate', evidence=read.evidence.copy())
                        read.warnings.append("Duplicate source read ID; record retained separately using NanoTel Serial when available")
                b.metrics["imported_read_records"] = Fact(A.AVAILABLE, len(b.reads), unit="records",
                    population=population, origin="presentation_aggregate", evidence=b.evidence.copy())
                if duplicates:
                    b.warnings.append("Duplicate read IDs exist; record count is not a unique-molecule count")
            else:
                b.metrics["imported_read_records"] = unavailable("Statistics exist but read detail is missing", A.MISSING)
            if label in raw and label in filtered:
                members = {identity(row) for row, _ in filtered[label][1]}
                for read in b.reads:
                    if read.original_id in members and not read.warnings:
                        read.filtering = Fact(A.AVAILABLE, "present_in_filtered_output",
                            evidence=[Evidence(filtered[label][2].id)])
                # Absence is not proof of failure; workbook empty sheets may be synthesized.
            if label in stat_rows:
                row, ev = stat_rows[label]
                b.evidence.append(ev)
                # Dynamic column name records the actual configured threshold.
                # Keep this R post-analysis percentage separate from NanoTel's.
                for field in row:
                    if re.fullmatch(r"below_\d+(?:\.\d+)?bp_pct", field):
                        b.metrics[field] = number(row, field, ev, unit="%",
                            population="R post-analysis filtered telomeres", maximum=100)
                for key, unit in (("amount_of_telomeres", "reads"), ("median_telomere_length", "bp"),
                                  ("mean_density", "fraction")):
                    b.metrics[key] = number(row, key, ev, unit=unit, population="post_filtered_telomeres",
                                            maximum=1 if unit == "fraction" else None)
            for key in ("total_reads", "telomeric_percentage", "tvr_percentage", "reads_with_tvrs"):
                b.metrics[key] = unavailable("Not explicitly exported in supported summary tables")
            for key in ("amount_of_telomeres", "median_telomere_length", "mean_density"):
                b.metrics.setdefault(key, unavailable("Post-filtered statistics table is unavailable"))
            # These adapters attach existing exports to the barcode model. They
            # do not select reads using thresholds or recalculate scientific calls.
            self.filtered_lengths(b, filtered.get(label))
            self.filter_reasons(b)
            self.log_counts(b)
            self.mapping(b)
            self.density_details(b)
            self.motif_details(b)
            from .supplementary import restore_summary_sources
            restore_summary_sources(self,b)
            from .coverage import import_coverage
            import_coverage(self, b)
            from ..shared.repeat_categories import separate_read_categories
            separate_read_categories(self, b)
            from .repeat_summary import prepare_repeat_summaries
            prepare_repeat_summaries(self, b)
            import_statistics(self, b, number)
            # R omits empty barcodes from its statistics table. An explicit
            # NanoTel zero plus an empty imported population establishes zero
            # here too: downstream filtering cannot add telomeric reads.
            # Do not infer zero from absent files or mix positive populations.
            empty_count = b.metrics.get('nanotel_final_number_of_telomeric_reads_post_filtration')
            if (stat_rows and label not in stat_rows and not b.reads and empty_count
                    and empty_count.status == A.AVAILABLE and empty_count.value == 0):
                b.metrics['amount_of_telomeres'] = Fact(
                    A.AVAILABLE, 0, unit='reads', population='post_filtered_telomeres',
                    origin='presentation_aggregate', evidence=empty_count.evidence.copy())
                b.metrics['filtered_length_records'] = Fact(
                    A.AVAILABLE, [], unit='bp', population='post_filtered_telomeres',
                    origin='presentation_aggregate', evidence=empty_count.evidence.copy())
            if self.metadata.get('stages', {}).get('summary_only') is not True:
                if self._track_store is None:
                    from ..storage.track_store import TrackStore
                    self._track_store = TrackStore()
                self._track_store.spill(b)
            barcodes.append(b)

        if barcode_labels:
            self.progress(f"Dashboard: barcode loading {len(barcode_labels)}/{len(barcode_labels)} (complete)")

        # A standalone/partially completed run may have NanoTel analysis exports
        # without R post-analysis tables. Use one population for the whole run;
        # never silently mix the two filtering definitions across barcodes.
        if barcodes and not filtered and not stat_rows:
            from .nanotel_final import import_final_population
            for barcode in barcodes:
                import_final_population(self, barcode, number)

        if not barcodes:
            self.warnings.append("No supported barcode summaries or statistics found; this is not proof of zero reads")
        stages = {key: Fact(A.AVAILABLE, value, evidence=self.meta_evidence)
                  for key, value in self.metadata.get("stages", {}).items()}
        for key in ("mapping", "methylation", "summary_only"):
            stages.setdefault(key, unavailable("Run stage was not explicitly recorded"))
        settings = Fact(A.AVAILABLE, self.metadata["settings"], evidence=self.meta_evidence) if self.metadata.get("settings") is not None else unavailable("Settings snapshot not supplied")
        organism = Fact(A.AVAILABLE, self.metadata["organism"], evidence=self.meta_evidence) if self.metadata.get("organism") else unavailable("Organism not recorded in summary files")
        # Recover organism only from explicit run-log declarations, and only if
        # all declarations agree. Reference filenames are not an organism source.
        if organism.status != A.AVAILABLE:
            found = []
            for path in self.files("*.log"):
                if path.name.startswith("nanotel_"):
                    continue
                for line_number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    match = re.search(r" - INFO - Organism: ([A-Za-z]+)\s*$", line)
                    if match:
                        found.append((match.group(1), Evidence(self.source(path, "log").id, line_number)))
            if found and len({value for value, _ in found}) == 1:
                organism = Fact(A.AVAILABLE, found[0][0], evidence=[ev for _, ev in found])
        # Log-only projects establish the organism after mapping import. Refresh
        # presentation labels now, preserving the raw reference and all mappings.
        if organism.status == A.AVAILABLE:
            from ..shared.mapping_labels import annotate_alignment
            for barcode in barcodes:
                for read in barcode.reads:
                    if read.alignments.status == A.AVAILABLE:
                        for alignment in read.alignments.value:
                            annotate_alignment(alignment, organism.value, read.alignments.evidence)
        from ..shared.organism import km_requested, without_km
        options = self.metadata.get('settings', {})
        options = options.get('nanotel_analysis', options.get('nanotel', options))
        if not km_requested(options):
            for barcode in barcodes:
                figure = barcode.metrics.get('saved_barcode_figures')
                if figure and figure.status == A.AVAILABLE:
                    figure.value = without_km(figure.value)
        label = self.root.parent.name if self.root.name.lower() == "results" else self.root.name
        run = Run(safe_id("run", label), label, organism, settings, stages,
                  barcodes, list(self.sources.values()), {}, self.warnings)
        run.metrics["barcode_count"] = Fact(A.AVAILABLE, len(barcodes), unit="barcodes",
            population="imported_barcodes", origin="presentation_aggregate",
            evidence=[Evidence(s.id) for s in run.sources]) if run.sources else unavailable("No supported sources found", A.MISSING)
        for key in ("total_reads", "telomeric_reads", "telomeric_percentage", "median_telomere_length"):
            run.metrics[key] = unavailable("No source-reported run-wide statistic in supported exports; see barcode statistics")
        # Enforce model-wide ID/evidence/value invariants after every adapter has
        run.metrics["detected_chromosomes"] = detected_chromosomes(run)
        # contributed its sources, before handing the model to the renderer.
        validate(run)
        run._track_store = self._track_store
        self._track_store = None  # The returned model owns its temporary tracks.
        return run

    def filter_reasons(self, barcode):
        """Import current R filtration decisions without inferring old reasons."""
        paths = self.files(barcode.label + '_filtration_reasons.csv')
        if len(paths) > 1:
            barcode.warnings.append('Ambiguous filtration reason exports; reasons not imported')
            return
        table = self.csv_table(paths[0]) if len(paths) == 1 else self.saved_statistics.get('audit_' + barcode.label)
        if not table:
            return
        index = ReadIndex(barcode.reads)
        found = {}
        for row, evidence in table[1]:
            targets = index.find(row.get('read_id'), row.get('Serial'))
            if len(targets) == 1 and isinstance(row.get('reason'), str) and row['reason']:
                found.setdefault(targets[0].id, []).append((row['reason'], evidence))
        for read in barcode.reads:
            entries = found.get(read.id, [])
            if len(entries) == 1:
                reason, evidence = entries[0]
                read.metrics['filter_reason'] = Fact(A.AVAILABLE, reason, evidence=[evidence],
                    population='current R post-analysis filtration')

    def filtered_lengths(self, barcode, table, length_field="Telomere_length_mismatch", population="post_filtered_telomeres"):
        """Use already-filtered lengths; reject inconsistent partial distributions.

        Args:
            barcode: Imported Barcode record containing reads, metrics and evidence.
            table: Table data used by this operation.
            length_field: Exported column containing the selected telomere length. Default: 'Telomere_length_mismatch'.
            population: Label identifying the measurement population. Default: 'post_filtered_telomeres'.

        Returns:
            None.
        """
        # Accept the exported filtered population as-is. Validate every row and compare
        # its size with the source summary before exposing a complete distribution.
        key = "filtered_length_records"
        barcode.metrics[key] = unavailable("Filtered per-read lengths were not exported")
        if not table:
            return
        rows = []; seen = set(); occurrences = {}
        by_report_id = {read.id: read for read in barcode.reads}
        index = ReadIndex(barcode.reads)
        for row, ev in table[1]:
            rid = identity(row)
            length = number(row, length_field, ev, unit="bp")
            serial = serial_number(row.get('Serial'))
            occurrence = occurrences.get(rid, 0) + 1
            occurrences[rid] = occurrence
            record_key = (rid, serial) if serial is not None else (rid, 'occurrence', occurrence)
            if not rid or record_key in seen or length.status != A.AVAILABLE:
                barcode.metrics[key] = unavailable("Filtered lengths contain missing IDs, repeated source records or invalid lengths", A.INVALID)
                return
            seen.add(record_key)
            # R may strip FASTQ header annotations in filtered tables. Join the
            # first read-ID token only when it identifies exactly one molecule.
            matching = index.find(rid, serial)
            record_id = matching[0].id if len(matching) == 1 else safe_id('r', 'filtered', barcode.id, rid, serial, occurrence)
            method_lengths = {}
            for method, suffix in [('exact', ''), ('mismatch', '_mismatch'), ('tvr_inclusive', '_mismatch_tvr'), ('tvr_only', '_tvr_only'), ('tsq_inclusive', '_tsq')]:
                if 'Telomere_length' + suffix not in row:
                    continue
                fact = number(row, 'Telomere_length' + suffix, ev, unit='bp')
                method_lengths[method] = fact.value if fact.status == A.AVAILABLE else None
            rows.append({"original_id": rid, "read_id": record_id, "length_bp": length.value,
                         "method_lengths_bp": method_lengths})
            if len(matching) == 1:
                target = by_report_id[matching[0].id]
                target.filtering = Fact(A.AVAILABLE, "present_in_filtered_output", evidence=[ev])
        # A source count mismatch means this cannot be advertised as the complete
        # filtered distribution, even if all individual length values are valid.
        reported = barcode.metrics.get("amount_of_telomeres")
        if reported and reported.status == A.AVAILABLE and reported.value != len(rows):
            barcode.metrics[key] = unavailable("Filtered row count disagrees with source summary", A.INVALID)
            return
        if not rows and (reported is None or reported.status != A.AVAILABLE):
            return  # Empty fallback sheets may be synthesized by the Excel writer.
        barcode.metrics[key] = Fact(A.AVAILABLE, rows, unit="bp", population=population,
            evidence=[Evidence(table[2].id, fields=["read_id", length_field])])

    def log_counts(self, barcode):
        """Read exact labels emitted by NanoTel, not guessed read counts.

        Args:
            barcode: Imported Barcode record containing reads, metrics and evidence.

        Returns:
            None.
        """
        # Use one completed barcode log and exact NanoTel labels. Ambiguous or unfinished
        # logs cannot establish reliable totals and leave existing availability unchanged.
        paths = [p for p in self.files("nanotel_barcode*.log") if barcode_from_summary_filename(p.name) == barcode.label]
        if not paths:
            table = self.saved_statistics.get('Barcode source counts')
            rows = [(r,e) for r,e in table[1] if r.get('barcode') == barcode.label] if table else []
            if len(rows) == 1:
                row,ev=rows[0]
                for key in ('total_reads','detected_telomeric_reads','total_read_length_median_bp'):
                    barcode.metrics[key] = number(row,key,ev,unit='bp' if key=='total_read_length_median_bp' else 'reads',
                        population='detected_telomeric_reads' if key=='detected_telomeric_reads' else 'input_reads')
            elif rows:
                barcode.warnings.append('Ambiguous workbook input counts; counts not imported')
            return
        if len(paths) != 1:
            return
        path = paths[0]
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not any(line.startswith("Work ended at:") for line in lines):
            return
        # Older runs retain this statistic in the completed detector log only.
        starts = [i for i, line in enumerate(lines)
                  if line.strip() == 'Summary statistics of the sample reads length:']
        if len(starts) == 1:
            section = lines[starts[0]+1:starts[0]+6]
            for i, line in enumerate(section[:-1]):
                if 'Median' in line and 'Min.' in line and 'Max.' in line:
                    values = section[i+1].strip().split()
                    if len(values) == 6:
                        try:
                            med = float(values[2])
                            if math.isfinite(med) and med >= 0:
                                barcode.metrics['total_read_length_median_bp'] = Fact(
                                    A.AVAILABLE, med, unit='bp', population='input_reads',
                                    evidence=[Evidence(self.source(path, 'log').id, starts[0]+i+3)])
                        except ValueError:
                            pass
                    break
        for key, pattern in (("total_reads", r"Total reads in sample: (\d+)"),
                             ("detected_telomeric_reads", r"Number of reads which identified as Telomeric: (\d+)")):
            found = [(i, re.fullmatch(pattern, line.strip())) for i, line in enumerate(lines, 1)]
            found = [(i, match) for i, match in found if match]
            if len(found) == 1:
                row, match = found[0]
                barcode.metrics[key] = Fact(A.AVAILABLE, int(match.group(1)), unit="reads",
                    population="input_reads" if key == "total_reads" else "detected_telomeric_reads",
                    evidence=[Evidence(self.source(path, "log").id, row)])

    def read(self, row, ev, barcode_id, ordinal):
        """Adapt one exported row without selecting or recomputing telomere calls.

        Args:
            row: Source row or output row values.
            ev: Evidence linking the value to its source artifact and row.
            barcode_id: Stable internal barcode identifier.
            ordinal: Source row ordinal used to disambiguate internal identity.

        Returns:
            Read model retaining the original ID, exported calls, metrics and source evidence.
        """
        # Construct one source-row record, retaining exact, mismatch and TVR-inclusive
        # calls separately. Ordinals distinguish duplicate IDs without silently merging them.
        rid = identity(row)
        metrics = {"read_length": number(row, "sequence_length", ev, unit="bp")}
        # Serial is NanoTel's original read number (also used in read plots).
        # Preserve it as a display fact; hashed IDs still identify routes/joins.
        serial = number(row, "Serial", ev)
        if serial.status == A.AVAILABLE and (serial.value < 1 or serial.value != int(serial.value)):
            serial = unavailable("Invalid NanoTel read number", A.INVALID)
        metrics["read_number"] = serial
        if row.get("repeat_summary") not in (None, "", "NA", "Unavailable"):
            metrics["_repeat_summary_export"] = Fact(A.AVAILABLE, row["repeat_summary"], evidence=[ev])
        if row.get("mismatch_summary") not in (None, "", "NA", "Unavailable"):
            metrics["_mismatch_summary_export"] = Fact(A.AVAILABLE, row["mismatch_summary"], evidence=[ev])
        if row.get("repeat_coverage") not in (None, "", "NA", "Unavailable"):
            metrics["_repeat_coverage_export"] = Fact(A.AVAILABLE, row["repeat_coverage"], evidence=[ev])
        if row.get("tsq_tandem_counts") not in (None, "", "NA", "Unavailable"):
            metrics["tsq_tandem_counts"] = Fact(A.AVAILABLE, row["tsq_tandem_counts"], evidence=[ev])
        calls = {}
        warnings = []
        for method, suffix in (("exact", ""), ("mismatch", "_mismatch"), ("tvr_inclusive", "_mismatch_tvr"), ("tvr_only", "_tvr_only"), ("tsq_inclusive", "_tsq")):
            keys = ["Telomere_start" + suffix, "Telomere_end" + suffix]
            evidence = [Evidence(ev.source_id, ev.row, keys)]
            length = metrics["read_length"].value
            interval = normalize_interval(row.get(keys[0]), row.get(keys[1]),
                convention="one_based_inclusive", space="nanotel_analyzed_read", evidence=evidence, length=length)
            reported = number(row, "Telomere_length" + suffix, ev, unit="bp")
            calls[method] = {"reported_length": reported,
                "density": number(row, "telo_density" + suffix, ev, unit="fraction", maximum=1),
                "raw_interval": interval["raw"], "interval": interval["normalized"],
                "original_read_orientation": unavailable("Source does not record reverse-complement/crop transformation")}
            if interval["normalized"].status == A.AVAILABLE and reported.status == A.AVAILABLE:
                coords = interval["normalized"].value
                if coords["end"] - coords["start"] != reported.value:
                    warnings.append(f"{method}: reported length differs from interval span; reported value retained")
        tracks = {key: unavailable("No compatible detailed export supplied")
                  for key in ("density", "motifs")}
        if self.metadata.get("stages", {}).get("summary_only") is True:
            tracks = {key: unavailable("Summary-only run: detailed tracks were not requested", A.NOT_REQUESTED) for key in tracks}
        tracks["methylation"] = self.unavailable_stage("methylation", "No molecule-level methylation export supplied")
        return Read(safe_id("r", barcode_id, rid, str(ordinal)), rid, barcode_id, metrics, calls,
            unavailable("Filtering membership is not established; absence does not mean failure"),
            self.unavailable_stage("mapping", "No unambiguous mapping record available"), tracks, [ev], warnings)

    def mapping(self, barcode):
        """Join saved alignments by read identity and preserve ambiguous matches.

        Native mapping tables take precedence over workbook fallbacks. Query
        intervals are displayed only when their coordinate convention is known.

        Args:
            barcode: Imported Barcode record containing reads, metrics and evidence.

        Returns:
            None.
        """
        # Prefer a single combined mapping export over its component files. Join cleaned
        # read IDs only when unique, retain all alignments and explicit chromosome-end labels.
        candidates = [p for p in self.mapping_paths
                      if barcode_from_summary_filename(p.name) == barcode.label]
        combined = [p for p in candidates if p.name.endswith("_combined.csv")]
        paths = combined or candidates
        if len(combined) > 1:
            barcode.warnings.append("Multiple combined mapping files; mapping join skipped")
            for read in barcode.reads:
                read.alignments = unavailable("Ambiguous combined mapping sources", A.INVALID)
            return
        if not paths:
            table = self.saved_statistics.get('Read mappings')
            if table:
                saved_reads = {}
                for row,ev in table[1]:
                    if row.get('barcode') == barcode.label:
                        saved_reads.setdefault(row.get('read_id'),[]).append((row,ev))
                for read in barcode.reads:
                    parts = saved_reads.get(read.id,[])
                    if not parts:
                        continue
                    try:
                        parts.sort(key=lambda item:item[0].get('Part',0))
                        if [r.get('Part') for r,_ in parts] != list(range(1,len(parts)+1)):
                            raise ValueError('Duplicate or missing mapping chunks')
                        saved=json.loads(''.join(r['Value'] for r,_ in parts))
                        ev=parts[0][1]
                        def restored(f):
                            """Restored.

                            Args:
                                f: Serialized Fact being restored.

                            Returns:
                                Fact instance.
                            """
                            status=A(f['status'])
                            return Fact(status,f.get('value') if status==A.AVAILABLE else None,
                                reason=f.get('reason',''),unit=f.get('unit'),population=f.get('population'),
                                origin=f.get('origin','source_reported'),evidence=[ev])
                        if saved['status']!='available' or not isinstance(saved.get('value'),list):
                            raise ValueError('Invalid saved alignment availability')
                        records=[{k:restored(f) for k,f in alignment.items()} for alignment in saved['value']]
                        for record in records:
                            annotate_alignment(record, self.metadata.get("organism"), [ev])
                        read.alignments=Fact(A.AVAILABLE,records,evidence=[e for _,e in parts])
                        barcode.evidence.append(ev)
                    except (ValueError,TypeError,KeyError,AttributeError):
                        read.alignments=unavailable('Invalid saved workbook alignment',A.INVALID)
                        barcode.warnings.append('Saved workbook alignment could not be imported')
            return
        if paths and self.metadata.get("stages", {}).get("mapping") is False:
            barcode.warnings.append("Mapping files exist although supplied metadata says mapping was disabled; source records are retained")
        index = {}
        for read in barcode.reads:
            index.setdefault(read.original_id.split()[0], []).append(read)
        matches = {}
        reversed_read = None
        orientation_evidence = []
        analysis_paths = self.files(barcode.label + '_analysis.json')
        if len(analysis_paths) == 1:
            try:
                analysis = json.loads(analysis_paths[0].read_text(encoding='utf-8-sig'))
                if analysis.get('barcode') == barcode.label:
                    flag = analysis.get('analyzed_read_reverse_complemented')
                    if type(flag) is bool:
                        reversed_read = flag
                        orientation_evidence = [Evidence(self.source(analysis_paths[0], 'json').id,
                            fields=['analyzed_read_reverse_complemented'])]
            except (OSError, ValueError, TypeError, AttributeError):
                barcode.warnings.append('Analyzed-read orientation metadata could not be read')
        if not analysis_paths:
            # Summary-only cleanup retains orientation in its source worksheets.
            # Use the explicit boolean; never guess from the alignment strand.
            table = self.saved_statistics.get('NanoTel analysis facts')
            orientation = [(r,e) for r,e in table[1] if r.get('Barcode')==barcode.label
                and r.get('Source field')=='analyzed_read_reverse_complemented'] if table else []
            if len(orientation)==1 and type(orientation[0][0].get('Value')) is bool:
                reversed_read=orientation[0][0]['Value']
                orientation_evidence=[orientation[0][1]]
        for path in paths:
            _, rows, source = self.csv_table(path)
            barcode.evidence.append(Evidence(source.id))
            for row, ev in rows:
                rid = str(row.get("read_id_clean") or row.get("read_id.x") or row.get("read_id") or "").split()
                targets = index.get(rid[0], []) if rid else []
                if len(targets) != 1:
                    barcode.warnings.append(f"Mapping row {ev.row}: unmatched or ambiguous read ID; join skipped")
                    for target in targets:
                        target.alignments = unavailable("Cleaned read ID matches multiple source records; mapping join is ambiguous", A.INVALID)
                    continue
                interval = normalize_interval(row.get("alignment_genome_start"), row.get("alignment_genome_end"),
                    convention=row.get('alignment_coordinate_convention') or self.metadata.get("mapping_coordinate_convention", "unknown"),
                    space="reference", evidence=[ev])
                alignment = {"reference": text_fact(row, "alignment_genome", ev),
                    "strand": text_fact(row, "alignment_direction", ev),
                    "mapq": number(row, "alignment_mapq", ev, maximum=255),
                    "chromosome": chromosome_fact(row.get("alignment_genome"), ev),
                    "arm": unavailable("Reference has no explicit chromosome-end label"),
                    **interval}
                annotate_alignment(alignment, self.metadata.get("organism"), [ev])
                from .query_alignment import query_alignment
                alignment.update(query_alignment(row, targets[0].metrics['read_length'].value,
                    reversed_read, [ev] + orientation_evidence))
                # SAM reserves 255 for unavailable MAPQ; it is not a high-quality
                # score and must not be plotted or displayed as one.
                if alignment["mapq"].value == 255:
                    alignment["mapq"] = unavailable("SAM MAPQ 255 means mapping quality unavailable", A.NOT_APPLICABLE)
                matches.setdefault(targets[0].id, []).append((alignment, ev))
        for read in barcode.reads:
            if read.id in matches:
                pairs = matches[read.id]
                read.alignments = Fact(A.AVAILABLE, [a for a, _ in pairs], evidence=[e for _, e in pairs])


def identity(row):
    # Support both known source identifier columns; preserve full header text
    # apart from surrounding whitespace so original source identity remains inspectable.
    """Normalized original read identifier, or an empty string when absent.

    Args:
        row: Source row or output row values.

    Returns:
        Normalized original read identifier, or an empty string when absent.
    """
    value = row.get("sequence_ID") or row.get("read_id")
    return str(value).strip() if value is not None else ""


def number(row, key, ev, *, unit=None, population=None, maximum=None):
    # Normalize one numeric source cell into a Fact, preserving field-level evidence.
    # Missing cells are unavailable; invalid values are invalid, never coerced to zero.
    """Import one numeric source field with availability and evidence.

    Args:
        row: Source row or output row values.
        key: Lookup key or field name.
        ev: Evidence linking the value to its source artifact and row.
        unit: Measurement or display unit. Default: None.
        population: Label identifying the measurement population. Default: None.
        maximum: Largest accepted numeric value, when specified. Default: None.

    Returns:
        Numeric Fact with source evidence, or an unavailable/invalid Fact.
    """
    value = row.get(key)
    if value is None or str(value).strip() in {"", "NA", "NaN", "nan"}:
        return unavailable(f"{key} not exported or unavailable")
    try:
        parsed = float(value)
        if isinstance(value, bool) or not math.isfinite(parsed) or parsed < 0 or (maximum is not None and parsed > maximum):
            raise ValueError()
        if unit in {"bp", "reads"} and not parsed.is_integer():
            # Summary medians can be fractional; individual lengths cannot.
            if population is None or unit == "reads":
                raise ValueError()
        return Fact(A.AVAILABLE, int(parsed) if parsed.is_integer() else parsed, unit=unit,
                    population=population, evidence=[Evidence(ev.source_id, ev.row, [key])])
    except (ValueError, TypeError, OverflowError):
        return unavailable(f"Invalid source value for {key}: {value!r}", A.INVALID)


def text_fact(row, key, ev):
    # Keep source text literal and attach the originating field; absent text stays
    # unavailable. HTML escaping belongs to the rendering layer.
    """Text Fact with source evidence, or an unavailable Fact.

    Args:
        row: Source row or output row values.
        key: Lookup key or field name.
        ev: Evidence linking the value to its source artifact and row.

    Returns:
        Text Fact with source evidence, or an unavailable Fact.
    """
    value = row.get(key)
    return Fact(A.AVAILABLE, str(value), evidence=[Evidence(ev.source_id, ev.row, [key])]) if value not in (None, "") else unavailable(f"{key} missing")


def import_results(root, metadata_path=None, progress=None) -> Run:
    """Read one results directory without modifying any scientific artifact.

    Args:
        root: Root directory or root data object for this operation.
        metadata_path: Metadata path. Default: None.

    Returns:
        Run model assembled from saved scientific exports.
    """
    # Public read-only entry point: create fresh importer state for each run so
    # source registries and warnings cannot leak between report builds.
    importer = ResultImporter(root, metadata_path, progress=progress)
    try:
        return importer.run()
    finally:
        importer.close()
