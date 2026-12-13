"""Shared compact presentation for post-analysis and reanalysis; raw logs stay intact."""
import re


class RecalculationLog:
    def __init__(self, reanalysis=True):
        self.reanalysis = reanalysis
        self.package_warning_shown = False
        self.json_depth = 0
        self.table = False
        self.barcode = None
        self.total = None
        self.index = 0
        self.input_reads = None
        self.last_mapping = None
        self.filtered_reads = 0
        self.detected_reads = 0
        self.filtered_barcodes = 0
        self.empty_barcodes = set()
        self.mapping_reads = 0
        self.mapping_skips_reported = set()
        self.dashboard_saved = False

    def format(self, line):
        line = line.strip()
        # Consolidate compatibility notices, while preserving every other warning.
        if re.search(r"package .+ was built under R version", line, re.I):
            if self.package_warning_shown:
                return None
            self.package_warning_shown = True
            return 'WARNING: Some R packages were built with another R version. Details are in the full run log.'
        if not self.reanalysis and re.match(
                r'^(?:(?:OK\s+)?PIPELINE COMPLETED SUCCESSFULLY|Total duration:|'
                r'Complete R analysis pipeline finished successfully|NanoTel: Processed)', line, re.I):
            return None
        # These stage summaries replace per-barcode chatter in the GUI only.
        # Source messages, identifiers and measurements remain in the run log.
        if re.fullmatch(r'(?:OK\s+)?NanoTel batch analysis completed successfully!?', line, re.I):
            summary = (f'Telomere filtering complete: {self.filtered_reads:,} of '
                       f'{self.detected_reads:,} reads passed across {self.filtered_barcodes} barcodes.')
            if self.empty_barcodes:
                summary += f' {len(self.empty_barcodes)} empty barcodes skipped.'
                return 'WARNING: ' + summary
            return summary
        match = re.fullmatch(r'Processing complete\. Success:\s*(\d+) Skipped \(no reads\):\s*(\d+) Failed:\s*(\d+)', line, re.I)
        if match:
            successful, skipped, failed = map(int, match.groups())
            summary = (f'Mapping filtering complete: {successful} barcodes; '
                       f'{self.mapping_reads:,} reads with selected mappings; '
                       f'{skipped} skipped; {failed} failed.')
            return ('ERROR: ' if failed else '') + summary
        match = re.fullmatch(r'(?:WARNING:\s*)?Skipped barcodes \(no reads\):\s*(barcode\d+(?:,\s*barcode\d+)*)', line, re.I)
        if match:
            skipped = set(re.findall(r'barcode\d+', match[1].lower()))
            unexpected = skipped - self.empty_barcodes - self.mapping_skips_reported
            self.mapping_skips_reported.update(skipped)
            if unexpected:
                return 'WARNING: No selected mappings for: ' + ', '.join(sorted(unexpected)) + '.'
            return None
        important = re.search(r'\b(?:warning|error|failed|failure|halted|traceback|cancelled)\b', line, re.I)
        # Diagnostics must survive even if they interrupt a configuration/table dump.
        if important:
            self.table = False
            match = re.search(r'Missing analysis values in (\d+) row\(s\) of (barcode\d+)_summary\.csv(?::\s*(.*))?', line, re.I)
            if match:
                count = int(match[1])
                subject = '1 read has' if count == 1 else f'{count} reads have'
                serials = re.findall(r'NanoTel Serial (\d+)', match[3] or '')
                identifiers = f' (NanoTel source: {", ".join(serials)})' if serials else ''
                return (f'WARNING: {match[2].lower()}: {subject} missing analysis values'
                        f'{identifiers}. Details are in the full run log.')
            match = re.search(r'Empty NanoTel dataset: (barcode\d+)_summary\.csv', line, re.I)
            if match:
                self.empty_barcodes.add(match[1].lower())
                return None
            return line
        if self.json_depth or line == '{':
            # Ignore braces inside quoted JSON strings, including escaped quotes.
            structure = re.sub(r'"(?:\\.|[^"\\])*"', '', line)
            self.json_depth = max(0, self.json_depth + structure.count('{') - structure.count('}'))
            return None
        if line == 'NanoTel Summary Statistics:' or line.startswith('Generating summary statistics across all barcodes') or line.startswith('<chr>'):
            self.table = True
            return None
        if self.table:
            if re.match(r'^(?:\d+\s|barcode\b|\w+_|<|#|$)', line):
                return None
            self.table = False
        match = re.match(r'Found (\d+) NanoTel summary files$', line, re.I)
        if match:
            self.total = int(match[1])
            return f"{'Refiltering' if self.reanalysis else 'Filtering'} {self.total} barcodes"
        match = re.match(r'(?:Processing NanoTel file:\s*|Refiltering )(barcode\d+)(?:_summary\.csv)?', line, re.I)
        if match:
            self.barcode = match[1].lower()
            self.index += 1
            self.input_reads = None
            return None
        match = re.match(r'Applied density and start position filters:\s*(\d+)\s*->', line)
        if match:
            self.input_reads = int(match[1])
            return None
        if line.startswith('Applied minimum read length filter:'):
            return None
        match = re.match(r'Final filtering complete:\s*\d+\s*->\s*(\d+) reads for (barcode\d+)', line, re.I)
        if match:
            self.filtered_reads += int(match[1])
            self.detected_reads += self.input_reads or 0
            self.filtered_barcodes += 1
            return None  # The existing progress bar displays each barcode.
        match = re.match(r'Processing \d+ BAM files for barcode:\s*(barcode\d+)', line, re.I)
        if match:
            barcode = match[1].lower()
            if barcode == self.last_mapping:
                return None
            self.last_mapping = barcode
            return None
        if re.match(r'STEP 1: NANOTEL ANALYSIS', line, re.I):
            return 'Telomere filtering'
        if re.match(r'STEP 2: MAPPING ANALYSIS', line, re.I):
            return 'Saved mapping filtering' if self.reanalysis else 'Mapping filtering'
        match = re.match(r'Completed processing for (barcode\d+) - Total reads:\s*(\d+)', line, re.I)
        if match:
            self.mapping_reads += int(match[2])
            return None
        if line.startswith('Generating All Barcodes dashboard and Excel workbook'):
            return 'Generating dashboard and Excel workbook...'
        if line.startswith('Post-analysis trimming:'):
            return line.replace('Post-analysis trimming:', 'Input trimming:', 1)
        if line.startswith('Dashboard: /') or re.match(r'^Dashboard: [A-Za-z]:', line):
            self.dashboard_saved = True
        if line.startswith('Dashboard ready:') and self.dashboard_saved:
            return None
        if line.startswith('Post-analysis complete:'):
            return None if self.dashboard_saved else 'Dashboard ready: ' + line.split(':', 1)[1].strip()
        if not line or set(line) <= {'=', '-', '#', ' '}:
            return None
        if re.match(
            r'^(?:DEBUG\b|Starting |Command:|Location:|Exit code:\s*0$|'
            r'Successfully (?:read|wrote):|Loaded (?:alignment|NanoTel) data:|'
            r'Created |Creating |Extracting read IDs|Extracted \d+ unique read IDs|'
            r'After (?:NanoTel matching|removing unmapped|MAPQ/position filtering):|'
            r'BAM file:|Processing BAM file |Processing mapping for barcode:|'
            r'Processing (?:barcodes|NanoTel files):|Configuration loaded|'
            r'(?:Input directory|Output directory|Base output directory|BAM directory|Filtered NanoTel dir|Alignment summary):|'
            r'(?:Density threshold|Max telomere start|Maximum edge distance|Minimum read length):|'
            r'Looking for |All .*prerequisites validated|Validating .*prerequisites|'
            r'All required packages loaded|Found |Unique barcodes found:|Barcode BARCODE\d+\s*:|'
            r'Generating (?:summary statistics|NanoTel analysis report|mapping analysis report|comprehensive pipeline report)|'
            r'(?:Summary statistics|Analysis report|Mapping report|Complete pipeline report) saved to:|'
            r'(?:OK\s+)?(?:NanoTel|Mapping) batch analysis completed|Batch processing complete|Processed \d+ barcodes|'
            r'Skipping (?:NanoTel|mapping|methylation) analysis|Output directories initialized|KM disabled for (?:reanalysis|recalculation|re-filtering)|'
            r'Skipping mapping for .*no detected telomeric reads|No reads remain after mapping filters for BAM file|No alignments passed filters for barcode:|'
            r'Post-analysis(?:$| steps:|: restoring)|Running post-analysis pipeline|'
            r'(?:OK\s+)?(?:.*NanoTel analysis completed successfully|Analysis completed successfully)|'
            r'(?:OK\s+)?All .*prerequisites validated|Excel: (?:streaming barcode tables|formatting tables)$|'
            r'NanoTel mapping input directory:|Mapping: MAPQ,|Mapping selection:|Final merged data:|'
            r'(?:Running: |(?:OK\s+)?)BAM (?:filtering|indexing)(?: completed successfully)?$|'
            r'Filtered BAM created:|Successfully processed (?:BAM file |\d+ barcodes)|'
            r'(?:OK\s+)?Mapping analysis completed successfully!?$|'
            r'(?:OK\s+)?[^A-Za-z]*Mapping analysis completed successfully$|'
            r'(?:OK\s+)?PIPELINE COMPLETED SUCCESSFULLY$|Total duration:|'
            r'Complete R analysis pipeline finished successfully!?$|NanoTel: Processed|Mapping: Processed|'
            r'(?:OK\s+)?Command completed in |(?:OK\s+)?Post-analysis completed\.$|'
            r'Mapping filter mode:)', line, re.I):
            return None
        return line
