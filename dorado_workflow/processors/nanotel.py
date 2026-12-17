"""
NanoTel Processor Module
========================

Handles telomere analysis using the NanoTel R script.
Processes FASTQ files to identify and analyze telomeric sequences.
"""

from pathlib import Path
from typing import Dict, List, Optional
import gzip
import json
import math
import re
import tempfile
from .base import ProcessorBase, ProcessorResult, WorkflowContext
from ..utils.cancellation import WorkflowCancelled
from ..utils.analysis_constants import NANOTEL_RECORDS_PER_CHUNK, FASTQ_LINES_PER_RECORD
from ..utils.analysis_validation import tvr_pattern_warnings
from ..utils.shell_commands import format_command
from dorado_workflow.reports.exports.kaplan_meier import write_km_run_statistics
from dorado_workflow.reports.shared.organism import km_requested


class NanoTelProcessor(ProcessorBase):
    """
    Processor for running NanoTel telomere analysis.

    Responsibilities:
    - Validate FASTQ input directory exists
    - Validate NanoTel R script is available
    - Process each barcode's FASTQ files through NanoTel
    - Organize output by barcode
    - Track success/failure per barcode
    - Collect statistics on telomere analysis

    Configuration used:
    - nanotel_script: Path to NanoTel.R script
    - telomere_pattern: Pattern to search for (e.g., "CCCTAA")
    - min_density: Minimum telomere density threshold
    - use_filter: Apply filtering
    """

    def __init__(self, context: WorkflowContext):
        """Initialize NanoTel processor.

        Args:
            context: WorkflowContext with all shared resources

        Returns:
            None; initializes the instance.
        """
        super().__init__(context)

        # Define output directory
        self.output_dir = self.context.path_manager.get_nanotel_output_dir_path()
        self._pending_result_file = None
        self._hiding_environment_details = False
        self._shown_result_dirs = set()
        # In-memory handoff to fresh subtelomeric mapping; no source manifest
        # file is created. Reset at each execute() to avoid reusing an old run.
        self.mapping_sources = []
        self.barcode_inputs = []

    def validate_inputs(self, fastq_dir: str) -> bool:
        """
        Validate that all prerequisites for NanoTel analysis are met.

        Args:
            fastq_dir: Path to directory containing FASTQ files (with barcode subdirs)

        Returns:
            True if validation passes, False otherwise
        """
        self.context.logger.info("Validating NanoTel inputs...")

        # Check if input directory exists
        fastq_path = Path(fastq_dir)
        if not fastq_path.exists():
            self.context.logger.error(f"FASTQ directory not found: {fastq_dir}")
            return False

        if not fastq_path.is_dir():
            self.context.logger.error(f"FASTQ path is not a directory: {fastq_dir}")
            return False

        # Check if Rscript is available
        if not self.context.validate_tools(['Rscript']):
            return False

        # Validate NanoTel script exists
        nanotel_script = self.context.config_manager.get_nanotel_script_path()
        if not Path(nanotel_script).exists():
            self.context.logger.error(f"NanoTel script not found: {nanotel_script}")
            return False

        # Check if there are any FASTQ files or barcode directories
        fastq_files = [path for path in fastq_path.rglob("*.fastq*") if path.is_file()]
        if not fastq_files:
            self.context.logger.error(f"No FASTQ files found in: {fastq_dir}")
            return False

        empty_files = [str(path) for path in fastq_files if path.stat().st_size == 0]
        if empty_files:
            self.context.logger.error("Empty FASTQ input files: " + ", ".join(empty_files))
            return False

        self.context.logger.info(f"Found {len(fastq_files)} FASTQ files")

        # Ensure output directory exists
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.context.logger.info("OK All NanoTel prerequisites validated")
        return True
    
    def execute(self, fastq_dir: str, parallel: bool = False,
                subtelomeric_output_dir=None) -> ProcessorResult:
        """
        Execute the NanoTel telomere analysis.

        Args:
            fastq_dir: Path to directory containing FASTQ files (with barcode subdirs)
            parallel: Run barcode processing in parallel (currently not implemented)
            subtelomeric_output_dir: Workflow-owned temporary folder for optional
                direct NanoTel mapping FASTA; None creates no cut sequences.

        Returns:
            ProcessorResult with success status, output directories, and statistics
        """
        self.log_start()
        self.mapping_sources = []
        self.barcode_inputs = []

        # Validate inputs first
        if not self.validate_inputs(fastq_dir):
            result = ProcessorResult(
                success=False,
                error="Input validation failed"
            )
            self.log_complete(result)
            return result

        try:
            # Emit advisory notices once per run, rather than once per barcode.
            # This never removes a selected motif or blocks analysis.
            settings = self.context.config_manager.get_nanotel_params()
            for notice in tvr_pattern_warnings(
                settings.get('tvr_patterns', []),
                settings.get('telomere_pattern', 'CCCTAA'),
                settings.get('tsq1_pattern') or 'AACCGC',
            ):
                self.context.logger.warning(notice)
            # Persist detection settings before processing starts. Both GUI and
            # CLI runs can resume after NanoTel without reselecting TVR/mismatch.
            snapshot = self.context.path_manager.get_reports_dir_path() / "nanotel_source_settings.json"
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_text(json.dumps({
                "organism": self.context.config_manager.get_current_organism(),
                "reference_name": self.context.config_manager.config['paths'].get('reference_names', {}).get(self.context.config_manager.get_current_organism()),
                "nanotel_analysis": self.context.config_manager.get_nanotel_params(),
            }, indent=2), encoding="utf-8")
            # Discover barcode directories
            barcode_tasks = self._create_barcode_tasks(fastq_dir)
            if subtelomeric_output_dir is not None:
                # The workflow owns this temporary directory until alignment
                # finishes. NanoTel writes the already-oriented flanks directly.
                for task in barcode_tasks:
                    task['subtelomeric_fasta'] = (Path(subtelomeric_output_dir)
                        / task['barcode'] / 'subtelomeric.fasta')

            if not barcode_tasks:
                result = ProcessorResult(
                    success=False,
                    error="No barcode directories with FASTQ files found"
                )
                self.log_complete(result)
                return result

            self.context.logger.info(f"Processing {len(barcode_tasks)} barcodes")

            # Process each barcode
            # Note: parallel processing could be added later if needed
            km_sources = [
                Path(task['output_dir']) / f"{task['barcode']}_km_statistics.csv"
                for task in barcode_tasks
            ]
            # Compare before/after timestamps: an old --analysis export must not
            # enter a new run that did not request analysis (or failed this time).
            previous_km = {
                path: path.stat().st_mtime_ns if path.exists() else None
                for path in km_sources
            }
            results_per_barcode = self._process_barcodes_sequential(barcode_tasks)

            current_km = [
                path for task, path in zip(barcode_tasks, km_sources)
                if results_per_barcode.get(task['barcode']) and path.exists()
                and path.stat().st_mtime_ns != previous_km[path]
            ]
            # These CSVs contain KM only; r_analysis owns the general run summary.
            # Keep rates silent. Replace old aggregates with empty results if no
            # current KM exports exist, rather than presenting a previous run.
            if km_requested(self.context.config_manager.get_nanotel_params()) and (current_km or any((self.output_dir / name).exists() for name in (
                'km_barcode_statistics.csv', 'km_run_statistics.csv'
            ))):
                write_km_run_statistics(current_km, self.output_dir)

            # Collect statistics
            stats = self._collect_statistics(results_per_barcode)
            # The post-analysis step creates the run-level combined NanoTel
            # statistics after all barcode summaries have been filtered.

            # Determine overall success
            failed_barcodes = [bc for bc, success in results_per_barcode.items() if not success]
            overall_success = any(results_per_barcode.values())

            if failed_barcodes:
                self.context.logger.warning(
                    f"NanoTel failed for {len(failed_barcodes)} barcodes: "
                    f"{', '.join(failed_barcodes)}. "
                    + ("Continuing mapping and reports for successful barcodes only."
                       if overall_success else "No barcodes completed successfully.")
                )

            # Create result
            result = ProcessorResult(
                success=overall_success,
                output_paths={
                    'output_dir': self.output_dir,
                    'nanotel_output': self.output_dir
                },
                statistics=stats,
                error=None if overall_success else f"Failed for barcodes: {failed_barcodes}"
            )

            self.context.logger.info(f"NanoTel output: {self.output_dir}")
            self.log_complete(result)
            return result

        except WorkflowCancelled:
            raise
        except Exception as e:
            error_msg = f"NanoTel analysis failed: {str(e)}"
            self.context.logger.error(error_msg)
            result = ProcessorResult(
                success=False,
                error=error_msg
            )
            self.log_complete(result)
            return result

    def _create_barcode_tasks(self, fastq_dir: str) -> List[Dict]:
        """
        Create processing tasks for each barcode directory.

        Args:
            fastq_dir: Path to directory containing barcode subdirectories

        Returns:
            List of task dictionaries with barcode info
        """
        fastq_path = Path(fastq_dir)
        tasks = []
        seen_barcodes = {}
        summary_only = bool(
            self.context.config_manager.get_nanotel_params().get(
                'summary_only', False
            )
        )

        # Find barcode directories
        barcode_dirs = sorted([
            d for d in fastq_path.iterdir()
            if d.is_dir() and 'barcode' in d.name.lower()
        ])

        for barcode_dir in barcode_dirs:
            # Check if this directory has FASTQ files
            fastq_files = list(barcode_dir.rglob("*.fastq*"))
            if not fastq_files:
                self.context.logger.warning(
                    f"No FASTQ files found in {barcode_dir.name}, skipping"
                )
                continue

            # Extract and normalize barcode name
            barcode_name = self.context.barcode_manager.extract_barcode(str(barcode_dir))
            if barcode_name:
                barcode_name = self.context.barcode_manager.normalize_barcode(barcode_name)
            else:
                barcode_name = barcode_dir.name

            if barcode_name in seen_barcodes:
                raise ValueError(
                    f"Input folders {seen_barcodes[barcode_name].name} and "
                    f"{barcode_dir.name} both resolve to {barcode_name}; "
                    "rename or combine them before running NanoTel"
                )
            seen_barcodes[barcode_name] = barcode_dir

            # Summary runs keep barcode files together so the final workbook is
            # the single entry point. Full runs retain their per-barcode folders.
            if summary_only:
                barcode_output_dir = self.output_dir
            else:
                barcode_output_dir = self.context.path_manager.get_barcode_nanotel_dir(
                    barcode_name
                )

            tasks.append({
                'barcode': barcode_name,
                'input_dir': barcode_dir,
                'output_dir': barcode_output_dir,
                'fastq_count': len(fastq_files),
                'total_chunks': self._count_fastq_chunks(fastq_files),
            })

        return tasks

    @staticmethod
    def _count_fastq_chunks(
        fastq_files: List[Path], records_per_chunk: int = NANOTEL_RECORDS_PER_CHUNK
    ) -> Optional[int]:
        """Count NanoTel chunks without loading the FASTQ reads into memory.

        Args:
            fastq_files: List[Path]; fASTQ inputs included in this barcode analysis.
            records_per_chunk: int; maximum number of FASTQ records in each chunk. Default: NANOTEL_RECORDS_PER_CHUNK.

        Returns:
            Scheduled chunk count, or None when it cannot be determined.
        """
        try:
            line_count = 0
            for fastq_file in fastq_files:
                opener = gzip.open if fastq_file.name.lower().endswith(".gz") else open
                with opener(fastq_file, "rb") as handle:
                    line_count += sum(1 for _ in handle)
            record_count = line_count // FASTQ_LINES_PER_RECORD
            return max(1, math.ceil(record_count / records_per_chunk)) if record_count else None
        except OSError:
            return None

    def _process_barcodes_sequential(self, tasks: List[Dict]) -> Dict[str, bool]:
        """
        Process each barcode sequentially.

        Args:
            tasks: List of barcode processing tasks

        Returns:
            Dictionary mapping barcode names to success status
        """
        results = {}

        for task in tasks:
            self.context.command_executor.check_cancelled()
            barcode = task['barcode']
            self.context.logger.info(
                f"Processing {barcode} ({task['fastq_count']} FASTQ files)..."
            )

            try:
                analysis_path = Path(task['output_dir']) / f"{barcode}_analysis.json"
                previous_analysis_stamp = (
                    analysis_path.stat().st_mtime_ns if analysis_path.exists() else None
                )
                command = self._build_command(task)
                # Stream R's progress messages so GUI users see them as NanoTel runs.
                self.context.command_executor.execute(
                    command,
                    stream_output=True,
                    gui_output_transform=lambda line, total=task.get('total_chunks'): (
                        self._format_gui_output(line, total)
                    ),
                )
                duration = self._last_command_duration()

                # Keep the identity resolved for this task. Alignment must not
                # rediscover it by searching the absolute source path.
                self.barcode_inputs.append({'barcode': barcode, 'input_dir': task['input_dir']})
                # Hand off the unfiltered summary and already-cut FASTA before
                # report cleanup moves/removes intermediate NanoTel artifacts.
                # Full and Summary use the same mapping sources; filtration
                # status is not used to decide which reads can be mapped.
                if task.get('subtelomeric_fasta') is not None:
                    self.mapping_sources.append({
                        'barcode': barcode,
                        'summary_csv': Path(task['output_dir']) / f'{barcode}_summary.csv',
                        'subtelomeric_fasta': task['subtelomeric_fasta'],
                    })

                # Mark as successful in barcode manager
                self.context.barcode_manager.register_success(barcode, 'nanotel')

                results[barcode] = True
                # Notify the GUI only after successful current-run output, never
                # from a stale file. The GUI presents the already-assessed JSON.
                if (analysis_path.exists()
                        and analysis_path.stat().st_mtime_ns != previous_analysis_stamp):
                    self.context.logger.info(f"NanoTel analysis JSON saved to: {analysis_path}")
                self.context.logger.info(f"OK NanoTel completed for {barcode}")

                if duration is None:
                    self.context.logger.info(
                        f"    NanoTel completed for {barcode}"
                    )
                else:
                    self.context.logger.info(
                        f"    NanoTel completed for {barcode} in {duration:.1f}s"
                    )

            except WorkflowCancelled:
                raise
            except Exception as e:
                # Mark as failed in barcode manager
                self.context.barcode_manager.register_failure(
                    barcode, 'nanotel', str(e)
                )

                results[barcode] = False
                # Keep partial exports out of recursive report discovery. The
                # original inputs and detailed command logs stay in place.
                self._isolate_failed_output(task)
                self.mapping_sources = [source for source in self.mapping_sources
                                        if source['barcode'] != barcode]
                self.barcode_inputs = [source for source in self.barcode_inputs
                                       if source['barcode'] != barcode]
                self.context.logger.error(f"ERROR NanoTel failed for {barcode}: {str(e)}")

        return results

    def _isolate_failed_output(self, task: Dict) -> None:
        """Preserve failed exports outside results so reports cannot use them.

        Full outputs have their own barcode folder; Summary outputs share a
        directory and are identified by the exact barcode filename prefix.
        Failure to isolate aborts rather than publishing partial data.
        """
        output = Path(task['output_dir'])
        root = self.output_dir.resolve()
        resolved = output.resolve()
        if output.is_symlink() or (resolved != root and resolved.parent != root):
            raise ValueError(f"Cannot isolate NanoTel output outside its results folder: {output}")
        if not output.exists():
            return
        if resolved == root:
            prefix = task['barcode'] + '_'
            candidates = [path for path in output.iterdir() if path.name.startswith(prefix)]
        else:
            candidates = [output]
        if not candidates:
            return
        failed_dir = self.context.path_manager.get_processing_dir_path() / 'failed_nanotel'
        failed_dir.mkdir(parents=True, exist_ok=True)
        destination = Path(tempfile.mkdtemp(prefix=task['barcode'] + '-', dir=failed_dir))
        for path in candidates:
            path.rename(destination / path.name)
        self.context.logger.warning(f"Incomplete {task['barcode']} outputs preserved at: {destination}")

    def _last_command_duration(self) -> Optional[float]:
        """Return the most recent command duration, if the logger recorded one.

        Inputs:
            None; uses instance state.

        Returns:
            Elapsed seconds for the last command, or None when unavailable.
        """
        commands = getattr(self.context.logger, "executed_commands", [])
        if not commands:
            return None
        duration = commands[-1].get("duration_seconds")
        return duration if isinstance(duration, (int, float)) else None

    def _format_gui_output(
        self, line: str, total_chunks: Optional[int] = None
    ) -> Optional[str]:
        """Turn verbose NanoTel result-writing diagnostics into concise GUI updates.

        Args:
            line: str; one line of source or process output.
            total_chunks: Optional[int]; total scheduled chunks for progress reporting. Default: None.

        Returns:
            Filtered or reformatted process-output text, or None to hide the line.
        """
        text = line.strip()

        chunk_match = re.match(r"processing chunk\s+(\d+)", text, re.IGNORECASE)
        if chunk_match:
            chunk_index = int(chunk_match.group(1))
            if total_chunks:
                return f"NanoTel: chunk {chunk_index} of {total_chunks} complete"
            return f"NanoTel: chunk {chunk_index} complete"

        if text.startswith("Work started at:"):
            return None

        if text.startswith("Log Path:"):
            self._hiding_environment_details = True
            return None
        if self._hiding_environment_details:
            if text.startswith("Log Start Time:"):
                self._hiding_environment_details = False
            return None

        if "The input argumetns for this run" in text or "The input arguments for this run" in text:
            return "NanoTel settings"
        if text and set(text) <= {"#"}:
            return None
        if text.startswith("The patterns to search:"):
            return text.replace("The patterns to search:", "Telomere pattern:", 1)
        if text.startswith("The sub-sequence length"):
            value = text.split(":", 1)[1].strip() if ":" in text else ""
            return f"Sub-sequence length: {value}"
        if text.startswith("The minimal density for a telomeric subseq:"):
            return text.replace(
                "The minimal density for a telomeric subseq:",
                "Minimum telomere density:",
                1,
            )

        if self._pending_result_file:
            self._pending_result_file = None
            result_dir = str(Path(text).parent) if text else ""
            if result_dir and result_dir not in self._shown_result_dirs:
                self._shown_result_dirs.add(result_dir)
                return f"Barcode results saved under: {result_dir}"
            return None

        if text.startswith("NanoTel summary CSV saved to:"):
            result_path = text.split(":", 1)[1].strip()
            if result_path:
                result_dir = str(Path(result_path).parent)
                if result_dir not in self._shown_result_dirs:
                    self._shown_result_dirs.add(result_dir)
                    return f"Barcode results saved under: {result_dir}"
            self._pending_result_file = True
            return None
        if text.startswith("NanoTel read IDs saved to:"):
            result_path = text.split(":", 1)[1].strip()
            if result_path:
                result_dir = str(Path(result_path).parent)
                if result_dir not in self._shown_result_dirs:
                    self._shown_result_dirs.add(result_dir)
                    return f"Barcode results saved under: {result_dir}"
            self._pending_result_file = True
            return None
        if (
            text.startswith("Checking ")
            or text.startswith("Work ended at:")
            or text.startswith(("C:\\", "C:/"))
        ):
            return None

        return line

    def _build_command(self, task: Dict) -> str:
        """
        Build the NanoTel R script command.

        Args:
            task: Task dictionary with barcode info

        Returns:
            Command string
        """
        # Get configuration parameters
        config = self.context.config_manager
        nanotel_params = config.get_nanotel_params()

        nanotel_script = config.get_nanotel_script_path()
        telomere_pattern = nanotel_params.get('telomere_pattern', 'CCCTAA')
        min_density = nanotel_params.get('min_density', 0.5)
        tvr_patterns = nanotel_params.get('tvr_patterns', [])
        max_mismatch = int(nanotel_params.get('max_mismatch', 1))
        summary_only = nanotel_params.get(
            'summary_only',
            nanotel_params.get('quick_run', False),
        )
        max_telomere_start = nanotel_params.get('max_telomere_start', 50)
        max_edge_distance = nanotel_params.get(
            'max_edge_distance',
            nanotel_params.get('min_edge_distance', 50),
        )
        short_threshold = int(
            nanotel_params.get('short_telomere_threshold_bp', 2000)
        )
        if short_threshold <= 0:
            raise ValueError('Short telomere threshold must be greater than zero')

        # Build command parts as individual arguments so paths with spaces
        # (for example "Telomere Analyzer") are quoted correctly.
        command_arguments = [
            "Rscript", "--vanilla",
            nanotel_script,
            "-i", str(task['input_dir']),
            "--save_path", str(task['output_dir']),
            "--log_path", str(
                self.context.path_manager.get_logs_dir_path()
                / f"nanotel_{task['barcode']}.log"
            ),
            "--patterns", str(telomere_pattern),
            "--tsq_pattern", str(nanotel_params.get("tsq1_pattern") or "AACCGC"),
            "--min_density", str(min_density),
            "--max_telomere_start", str(max_telomere_start),
            "--max_edge_distance", str(max_edge_distance),
            # Apply the checkbox to canonical telomere patterns only.
            # TVR and TSQ patterns always use exact matching in NanoTel.
            "--max_mismatch", str(max_mismatch),
            "--short_telomere_threshold_bp", str(short_threshold),
        ]

        # Numeric analysis belongs in both modes; KM requires an explicit opt-in.
        # NanoTel's summary flag suppresses plots and per-read artifacts only.
        command_arguments.append("--analysis")
        if task.get('subtelomeric_fasta') is not None:
            command_arguments.extend(['--subtelomeric_output', str(task['subtelomeric_fasta'])])
        organism = config.get_current_organism()
        if organism:
            command_arguments.extend(["--organism", str(organism)])

        if km_requested(nanotel_params):
            command_arguments.append("--include_km")

        if summary_only:
            command_arguments.append(self._summary_only_flag(nanotel_script))

        if tvr_patterns:
            if isinstance(tvr_patterns, str):
                tvr_patterns_arg = tvr_patterns
            else:
                tvr_patterns_arg = " ".join(str(pattern) for pattern in tvr_patterns)
            command_arguments.extend(["--tvr_patterns", str(tvr_patterns_arg)])

        return format_command(command_arguments)

    @staticmethod
    def _summary_only_flag(nanotel_script: str) -> str:
        """Use the clearest supported summary-only flag for the NanoTel script.

        Args:
            nanotel_script: str; path to the NanoTel R script.

        Returns:
            str: Text value.
        """
        try:
            script_text = Path(nanotel_script).read_text(encoding="utf-8")
        except OSError:
            return "--skip_single_read_outputs"

        if "--summary_only" in script_text:
            return "--summary_only"
        if "--quick_run" in script_text:
            return "--quick_run"
        return "--skip_single_read_outputs"


    def _collect_statistics(self, results_per_barcode: Dict[str, bool]) -> Dict[str, any]:
        """
        Collect statistics about the NanoTel analysis.

        Args:
            results_per_barcode: Dictionary of barcode processing results

        Returns:
            Dictionary of statistics
        """
        successful_barcodes = [bc for bc, success in results_per_barcode.items() if success]
        failed_barcodes = [bc for bc, success in results_per_barcode.items() if not success]

        stats = {
            'total_barcodes': len(results_per_barcode),
            'successful_barcodes': len(successful_barcodes),
            'failed_barcodes': len(failed_barcodes),
            'barcode_results': results_per_barcode,
        }

        # Count output files per barcode
        output_files_per_barcode = {}
        for barcode in successful_barcodes:
            barcode_dir = self.output_dir / barcode
            if barcode_dir.exists():
                output_files = list(barcode_dir.rglob("*"))
                output_files_per_barcode[barcode] = len(output_files)

        stats['output_files_per_barcode'] = output_files_per_barcode

        return stats

    def get_output_paths(self) -> Dict[str, Path]:
        """Get the expected output paths for this processor.

        Returns:
            Dictionary with 'output_dir' key

        Inputs:
            None; uses instance state.
        """
        return {
            'output_dir': self.output_dir
        }
