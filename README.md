# Telomere Analyzer

Analyze Oxford Nanopore telomere sequencing data through a graphical workflow
for Human, Mouse and Zebrafish. Start from raw POD5 signals, basecalled BAM or
FASTQ reads, or an existing NanoTel project.

The workflow combines Dorado basecalling and barcode separation, NanoTel
telomere detection, optional chromosome mapping, and downstream filtering and
statistics. Results are saved as an interactive HTML dashboard and an Excel
workbook, with barcode summaries and read-level measurements.

Use **Reanalyze** to change post-analysis filters and rebuild reports
from saved NanoTel measurements without repeating basecalling or sequence-level
telomere detection. The GUI is the installed entry point; backend commands remain
available for source-based workflows.

## Installation and tools

See the [installation guide](INSTALL.md) for Windows, Linux and macOS setup.
After installing, you can create a shortcut to open Telomere Analyzer by
double-clicking its icon. Follow the instructions for your operating system:

- [macOS](INSTALL.md#macos-app-icon-for-double-click-launching)
- [Linux](INSTALL.md#linux-app-icon-for-double-click-launching)
- [Windows](INSTALL.md#windows-app-icon-for-double-click-launching)

Use Python 3.10 or newer. Install the Python package from the repository root:

```sh
python -m pip install .
```

Python dependencies are declared in `pyproject.toml` (PySide6, openpyxl, reportlab and Plotly).
Install external tools separately and make them available in `PATH`:

- Dorado for basecalling and demultiplexing, plus the appropriate model.
- R / Rscript and the packages listed in [R dependencies](packaging/R_DEPENDENCIES.md).
- samtools for BAM conversion, indexing and inspection.
- minimap2 for new reference alignments.
- modkit when methylation pileup is requested.

Reference FASTA files and Dorado models must be supplied locally. See
[packaging notes](packaging/README.md) for resource and distribution limitations.

## Run the GUI

```sh
telomere-analyzer
```

From a source checkout:

```sh
python -m dorado_gui.main
```

### Choose input and analysis steps

On **Pipeline Setup**, choose a saved **Profile**, select the organism, and set
the input folder and **Output Path**. Then select the required **Analysis Steps**:

| Input Data | Analysis Steps | Purpose |
| --- | --- | --- |
| **POD5 (Raw Signals)** | **Basecalling**, optionally followed by **NanoTel Analysis** | Call bases and separate barcodes; add NanoTel to analyze telomeres. |
| **BAM (Basecalled)** | **NanoTel Analysis** | Convert existing basecalled reads to FASTQ for telomere analysis. |
| **FASTQ** | **NanoTel Analysis** | Analyze sequence reads; use barcode folders directly or demultiplex unsplit input with the configured kit. |
| **NanoTel results** | **Reanalyze** | Refilter saved NanoTel measurements and regenerate reports. |

For a complete POD5-to-telomere workflow, select both **Basecalling** and
**NanoTel Analysis**. **Reanalyze** runs separately from those steps.
Mapping and base-modification options are available in their corresponding
analysis panels and require the appropriate reference files and tools.

Each run creates a new timestamped output directory. Follow progress in the
execution log and open the generated HTML report when the run completes.
**Cancel** stops active commands and prevents subsequent stages from starting.

### Analysis Options

Profile and organism defaults fill these controls; edit them on Pipeline Setup
to override them for the next run.

| Control | Meaning |
| --- | --- |
| **Minimum read length (bp)** | Minimum total read length, including sequence outside the telomere. |
| **Latest telomere start (bp)** | Latest accepted telomere start in the analyzed read. The same value also sets the read-margin/edge-distance threshold internally. |
| **Minimum density (%)** | Minimum telomeric repeat density, entered as a percentage in the GUI. |
| **Short telomere cutoff (bp)** | Length strictly below which a telomere is counted as short. This reporting cutoff does not itself remove reads. |
| **Run mapping** | Include chromosome mapping in the analysis. |
| **Allow 1 mismatch** | Allow one mismatch for canonical telomere motifs only. TVR and TSQ matches are always exact. |
| **Summary only** | Generate the shared dashboard with barcode pages and read tables, plus Excel, while omitting individual-read pages and detailed NanoTel outputs. |

Under **TVR Mode**, select **Preset**, **TSQ1**, **Manual**, or a combination.
Leave all modes unselected to analyze canonical telomeres without selected TVR
patterns. **Preset** forces exact matching and disables **Allow 1 mismatch**.
**TSQ1** initially enables that checkbox; it can be cleared when Preset is not
selected. Manual patterns must contain at least five A/C/G/T bases.

### Reanalyze saved NanoTel results

1. Select **NanoTel results** and choose the original project or its `results` folder.
2. Select **Reanalyze** under **Analysis Steps**.
3. Adjust the four numeric analysis options. If the original run included mapping,
   its saved alignments are refiltered automatically; there is no mapping toggle
   or new alignment step in Reanalyze.
4. Choose **Summary only** or a full report. **Output Path** defaults to `Recalculated results` inside the source project; each run creates its own timestamped folder there. You can choose another output location.
5. Run the analysis to regenerate filtered results, Excel and the dashboard.

Original TVR and mismatch settings are loaded from the source run and locked;
changing them requires a new NanoTel detection run. The recorded trimming state
is reused when available; legacy projects may require confirmation of whether
the reads were trimmed.

Reanalysis uses original before-filter NanoTel CSVs, including native sources
compressed in `results/supporting_data/source_data.zip` (or the legacy
`results/nanotel/supporting_data/source_data.zip` location), together with
the recorded settings. Legacy source worksheets remain supported. New Excel
files are presentation reports: keep the complete results folder for reanalysis;
a standalone dashboard or workbook is insufficient.
Mapping recalculation reuses the original unfiltered BAMs and alignment summary
in `processing/aligned`, applying the current filters without running alignment
again. Already filtered mapping outputs or Excel alone are insufficient; missing
original alignments produce an error instead of silently rerunning alignment.
The source project is preserved,
and each recalculation creates a new dashboard and Excel workbook. Read sequences
and detail tracks are read from the original project without copying, per-read
links, or ZIP extraction; keep that project available for future rebuilds.

A full report can reuse saved read sequences and detail tracks. Recalculation
does not recreate details that were never exported by the original run.

A completed full reanalysis contains its dashboard, `nanotel_results.xlsx`,
and one internal `supporting_data/source_data.zip` archive. The archive retains
exact native numeric tables, analysis fields and original detail references.
Loose sources are removed only after the archive has been saved and verified.
Logs and configuration remain in the technical directories. Legacy workbook-only
sources are retained separately under `reports/post_analysis_sources`.

### View results

The dashboard provides an overview and individual barcode pages with statistics,
length plots and searchable, sortable read tables. Available mapping and repeat
details depend on the selected analyses and saved source data. Full reports also
provide individual-read views; **Summary only** omits those views.

Barcode display names can be edited while keeping the original barcode ID
visible. Excluding a barcode removes it from overview graphs and the Key Statistics
table; its barcode page remains accessible. Graphs and tables have save controls,
and an Excel workbook is saved automatically with the run. Browser-only names
and exclusions do not modify that automatic workbook.

The unified Excel workbook combines before/after filtration data in one sheet
per barcode, using a filtration-status column. The summary distinguishes exact,
mismatch and TVR-inclusive measurements, their measured-read denominators and
short-telomere percentages. Barcode summary medians and short percentages use
after-filtration reads; per-barcode sheets retain all detected reads and their
filtration status. Excel is written row by row with centered cells and grouped
measurement headers. Raw sources are retained outside Excel in the verified
compressed source archive. Missing measurements remain **Unavailable**.
Original FASTQ inputs are not copied into `original_reads` in either Full or
Summary mode; keep the original input folder for access to those sequences.
Summary-only runs also remove local `reads` copies after successful report
publication. Numeric summaries and saved mapping results remain available for
reanalysis.

`barcode_summary.pdf` is saved automatically beside the Excel workbook in Full
and Summary modes, including CLI runs. It uses the same summary values and
grouped headers, with landscape pages and repeated headings for longer tables.

### Repeat composition and length statistics

Composition assigns each telomere base once. Exact canonical and TSQ matches
have priority. A longer TVR can override them only where the same TVR occurs
in at least two consecutive, complete copies inside the called telomere.
Equal-length canonical or TSQ matches retain priority over ordinary TVRs.
Lower-priority TVR and TSQ matches are rejected as whole matches rather than
shown as partial motifs. These rules affect composition, not telomere detection.

A run-log warning identifies selected TVRs made solely of multiple copies of
canonical or TSQ motifs, including cyclic phases and reverse complements.
The warning does not remove motifs or block analysis.

Barcode length summaries use medians; chromosome-end comparisons use means.
Statistics use available measurements for each method, so denominators can differ.

### Settings and profiles

Open **Settings & Configuration** in the sidebar:

- **Profile settings** stores the sequencing kit, organism-specific TVR presets
  and analysis defaults. Each organism has its own minimum read length, latest
  telomere start, minimum density and short-telomere cutoff within the profile.
- **App settings** stores shared Dorado model paths, reference genomes and the
  default output folder. **Save app settings** saves these independently of profile edits.

TVR presets are separate for Human, Mouse and Zebrafish. Add sequences individually
or paste a list; removal and restoring defaults support Undo. Empty presets are
allowed, and each pattern must contain at least five A/C/G/T bases. Canonical
telomere and TSQ1 motifs remain in the configuration and are not editable on the
Settings page. Choose a kit supported by your installed Dorado version; the kit
list follows the official
[Dorado CLI reference](https://software-docs.nanoporetech.com/dorado/latest/barcoding/barcoding/#cli-reference)
and preserves existing profile kit IDs.

Choose the active **Profile** at the bottom of the sidebar. **Save profile** saves
and activates its settings for subsequent runs. Profiles with custom resource
paths retain them; select **Use app paths**, then **Save profile**, to adopt shared paths.
Older settings migrate on save without losing custom paths.

Use **Create new profile**, **Import / Export**, or **Delete profile** to manage
profiles. Import/export uses workflow configuration JSON, also usable with the
backend `--config` option. **Lab default** cannot be deleted; deleting the active
profile switches back to it. Unsaved edits offer Save/Discard/Cancel when leaving
the page.

Profiles are stored in the operating system's user configuration directory at
`TelomereAnalyzer/profiles.json`, separately from `default_config.json`.
Each run receives its own configuration snapshot, so editing settings during a
run does not change that run's parameters.

## Run backend commands

Run these commands from the repository root. Common options `--config` and
`--output-dir` are accepted before or after the subcommand.

```sh
python -m dorado_workflow.main --help
python -m dorado_workflow.main --config lab_config.json --output-dir runs pod5 Trial_75 /data/pod5 --organism mouse
python -m dorado_workflow.main --config lab_config.json --output-dir runs fastq Trial_75 /data/fastq --organism human
python -m dorado_workflow.main --config lab_config.json --output-dir runs nanotel Trial_75 /data/fastq
python -m dorado_workflow.main --config lab_config.json --output-dir runs align Trial_75 /data/fastq --organism mouse
python -m dorado_workflow.main --config lab_config.json --output-dir runs r-analysis Trial_75 --no-mapping --no-methylation
```

The workflow commands are `pod5`, `fastq`, `nanotel`, `align`, `r-analysis` and `reanalyze`.

| Command | Command-specific options and behavior |
| --- | --- |
| `pod5 TRIAL INPUT` | `--mapping` / `--no-mapping` (off by default), `--methylation`, `--align-during-basecalling` |
| `fastq TRIAL INPUT` | FASTQ or BAM input; `--mapping` / `--no-mapping` (on by default), `--has-methylation`, `--bam-is-aligned` |
| `nanotel TRIAL INPUT` | Barcode FASTQ folders; Full runs detection only, Summary also filters and publishes reports |
| `align TRIAL INPUT` | Align input sequences only; does not run NanoTel or publish reports |
| `r-analysis TRIAL` | Process existing workspace outputs; filtration, mapping and methylation default to on; disable with `--no-filtration`, `--no-mapping`, `--no-methylation` |
| `reanalyze PROJECT` | Restore a saved project or results folder, refilter and rebuild reports; see options below |

The five fresh-run/workspace commands accept `--config`, `--output-dir` and
`--organism`. Of those commands, every command except `align` also accepts `--summary-only` / `--full` and `--include-km` /
`--no-include-km`; omitted values retain the configuration settings.
Use `python -m dorado_workflow.main COMMAND --help` for a command's full syntax.
The top-level `--help` and `--version` options are also available.

The built-in organisms are `mouse`, `human` and `zebrafish`; `--organism` also
accepts registered reference keys from the configuration. Omit it to retain the
configured default organism and its kit/analysis settings. `r-analysis` keeps its
`--no-filtration`, `--no-mapping` and `--no-methylation` switches. Use an individual
subcommand's `--help` for its arguments. The installed `telomere-analyzer` command
launches the GUI; it does not accept these backend subcommands.

The FASTQ workflow prepares barcode inputs, runs NanoTel, aligns and filters.
After successful telomere post-analysis, the shared workflow publishes the
dashboard and Excel workbook for both CLI and GUI runs, in Full or Summary mode.
No manual `publish_run_report` call is needed. An export failure returns a failed
workflow status while retaining completed scientific outputs for recovery.
Use `--summary-only` or `--full` and `--include-km` or `--no-include-km` to override
saved report settings. Other thresholds, TVR/TSQ sequences, mismatch settings,
tool paths and kits are read from `--config` through the shared configuration manager.
POD5 accepts `--mapping`, `--methylation` and `--align-during-basecalling`.
Methylation requires `basecalling.modified_bases` in the config. FASTQ mapping
defaults to on and can be disabled with `--no-mapping`; POD5 mapping defaults to
off unless requested directly or through methylation/basecalling alignment.
For already aligned BAM inputs with modification tags, use `fastq ...
--has-methylation --bam-is-aligned`; FASTQ files cannot provide those tags.
The `nanotel` command expects barcode folders and performs detection only in
Full mode. Its Summary mode also runs filtering to produce the compact reports.
Use `reanalyze` to restore a saved project and rebuild filtered reports:

```sh
python -m dorado_workflow.main reanalyze /data/PROJECT
python -m dorado_workflow.main reanalyze /data/PROJECT/results --summary-only --min-density 0.75 --short-telomere-threshold-bp 3000
```

It uses the same saved-project service as GUI Reanalyze. Options are
`--min-read-length` (bp; 0 disables the minimum-length filter),
`--max-telomere-start` (bp, also sets edge distance), `--min-density` (fraction),
`--short-telomere-threshold-bp`, `--summary-only` / `--full`, `--config`, and
`--output-dir`. Unspecified thresholds and report mode use the source settings.
Explicit thresholds are used directly, without the GUI's trimming adjustment.
If the original trimming state is missing, supply
`--trim-status trimmed` or `--trim-status untrimmed`.

Each invocation creates a new run folder, by default inside the source project's
`Recalculated results` folder. The original project is preserved. Organism,
TVR/TSQ, mismatch and KM settings remain inherited from the source; saved mapping
is refiltered if originally enabled. No new detection or alignment is run.
A standalone dashboard or presentation-only workbook is insufficient.

`r-analysis` operates on an existing analysis workspace; it does not restore an
archived project. There is no named GUI-profile selector on the CLI. Supply
workflow configuration JSON explicitly; GUI App settings and the selected GUI
profile are not loaded automatically by backend commands.
The raw NanoTel CLI remains available as `Rscript dorado_workflow/data/NanoTel.R --help`.
Its options are separate from the Python workflow CLI; for example, raw R accepts
`--max_mismatch`, whereas the Python workflow reads that value from configuration.
Both routes use the same NanoTel detection and repeat-composition implementation.
The advisory warning for redundant canonical/TSQ multiples is emitted by the
Python NanoTel processor; direct R invocation does not emit that warning.

Standalone report helpers are also available for existing results. These rebuild
reports or combine exported statistics; they do not run detection or refilter
saved measurements like `reanalyze`:

```sh
python -m dorado_workflow.reports.overview.dashboard RESULTS --output NEW_REPORT_FOLDER
python -m dorado_workflow.reports.interactive RESULTS --output NEW_REPORT_FOLDER
python -m dorado_workflow.reports.exports.kaplan_meier --output-dir OUTPUT_FOLDER BARCODE_KM_CSV
```

The interactive compatibility helper also accepts `--metadata FILE` for explicit
run metadata. Keep the source results available when rebuilding reports.

Example barcode layout:

```text
fastq/
  barcode02/reads.fastq
  barcode19/reads.fastq.gz
```

Do not mix unsplit FASTQ files at the root with barcode folders. Missing files,
empty uncompressed FASTQ files, invalid numerical settings and malformed summary
columns produce explicit errors. Missing analysis values are reported; existing
NA filtering rules are retained rather than converting unknown values to zeros.
An empty filtered result is distinct from a failed analysis.

## Configuration and units

Copy `dorado_workflow/configs/default_config.json` to a lab configuration file,
then set the paths for reference genomes, the Dorado model and the output root.
Relative configured resource paths are resolved against `dorado_workflow/`,
not against the shell's current directory. The GUI currently uses the bundled
configuration plus its on-screen overrides; `--config` is a backend option.

Existing setting names and defaults are retained. In `nanotel`:

- `min_density` and `density_threshold` are fractions between 0 and 1.
- `max_mismatch` is 0 or 1 and applies only to canonical motifs; TVR and TSQ searches use exact matches.
- `short_telomere_threshold_bp` is a positive integer in base pairs.
- `min_read_length`, `read_length`, `max_telomere_start` and `max_edge_distance`
  are measured in base pairs. Optional minimum-length filtering can be disabled
  with null. Existing precedence is retained: the R batch reader prefers
  `min_read_length` over `read_length` when both are present.
- TVR presets, manual patterns and TSQ1 settings keep their current behavior.

Operational constants are documented in `utils/analysis_constants.py`: 10,000
reads per NanoTel chunk (progress estimation), four lines per unwrapped FASTQ
record and a 0.05-second pipeline polling interval. They do not change biological
thresholds. The four-line counter is a progress estimate, not a full FASTQ validator.

## Output files

Default layout (directory names can be configured):

```text
<output_base>/<trial_or_timestamped_run>/
  processing/
    basecalled/
    demultiplexed/
    fastq/
    aligned/
  results/
    nanotel/
    mapping/
    methylation/
    nanotel_summary.xlsx       # Summary mode
  logs/
```

Full and Summary use one streaming Excel writer. Native raw and filtered CSVs,
analysis metadata and saved barcode figures are compressed under
`supporting_data/source_data.zip` after publication. Per-read motif and
density tracks retain their existing native storage and are omitted from
Summary loading when compact summaries suffice. Imported Full read tracks are
spilled to a temporary file between barcodes; HTML payloads are also written
incrementally. Temporary files are released on completion or failure, trading
temporary disk space for bounded track memory. No source-fact cells
or detailed motif arrays are embedded in newly generated Excel workbooks.
Visible worksheet values and existing output filenames are preserved. `nanotel_summary_statistics.csv` retains its
threshold-dependent `below_<threshold>bp_pct` column. Alignment writes a temporary
BAM and publishes the final filename only if every pipeline tool succeeds.

## Module responsibilities

- `dorado_workflow/operators/`: stage orchestration and cancellation boundaries.
- `dorado_workflow/processors/`: tool execution and stage-specific validation.
- `dorado_workflow/managers/`: paths, configuration and barcode bookkeeping.
- `dorado_workflow/data/NanoTel.R`: sequence-level telomere detection.
- `dorado_workflow/r_analysis/functions/`: downstream calculations and filtering.
  `calculate_nanotel_summary_stats()` performs calculation without file output;
  its existing caller handles writing and logging.
- `dorado_workflow/reports/exports/`: shared streaming Excel report rendering.
- `dorado_workflow/utils/`: logging, command execution, quoting, cancellation,
  numerical-setting validation and operational constants.
- `dorado_gui/services/`: GUI-to-workflow settings and dispatch.
- `dorado_gui/gui/sections/execution_log_section.py`: log and progress presentation.
- `dorado_gui/gui/widgets/advanced_controls.py`: reusable advanced-option controls.

## Verification

Before release, validate an installed package and a representative sequencing
run in Full and Summary modes. Check the generated HTML, Excel and PDF, then
reload the saved results to confirm that reanalysis preserves source values.
Temporary development test scripts are not distributed in this checkout.

## Follow-up work

Review these separately before changing scientific behavior:

- Barcode-level concurrency is not implemented: NanoTel barcodes run sequentially,
  while each barcode can use R workers internally. The legacy
  `processing_options.parallel_processing` and `max_parallel_workers` settings
  do not currently enable simultaneous barcode execution.
- Reconcile `read_length` and `min_read_length` precedence between GUI and R.
- Investigate exact TVR matching when patterns are supplied as a scalar string
  rather than a list; the core R branches are not identical.
- Validate full plotting, parallel processing, mapping and methylation on real
  lab data, including truncated/compressed FASTQ inputs and missing-value cases.

Supporting data is stored directly in `results/supporting_data/`. Reanalyze also
recognizes older `results/nanotel/supporting_data/` projects. Keep this folder
with the results when moving a saved project.

Summary mode retains compact per-read mismatch composition counts, so the
Mismatch patterns chart remains available when one-mismatch analysis was
requested and complete measurements exist. No match positions are stored.
These counts also support new filter selections during Reanalyze. Older
Summary runs without motif details or these counts cannot reconstruct the chart.
