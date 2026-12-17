"""GUI pipeline runner.

This module is the thin adapter between the Qt GUI and the workflow package.
It translates GUI state into workflow flags, applies user-configured overrides,
and routes execution to the correct high-level workflow method.
"""

import sys
import time
from datetime import datetime
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent.parent
dorado_workflow_path = project_root / "dorado_workflow"
sys.path.insert(0, str(dorado_workflow_path))
sys.path.insert(0, str(project_root))

from dorado_workflow.main import setup_context
from dorado_workflow.utils.cancellation import WorkflowCancelled
from dorado_workflow.operators.reanalysis import _resolve_telomere_start
from dorado_workflow.utils.analysis_validation import parse_tvr_patterns, validate_tvr_patterns
from dorado_workflow.operators.workflow_operator import WorkflowOperator

APP_OUTPUT_FOLDER = "Telomere Analyzer"


def run_pipeline(
        *,
        trial_name: str = None,
        pod5_path: str = "",
        fastq_path: str = "",
        bam_path: str = "",
        project_path: str = "",
        do_post_analysis: bool = False,
        output_dir: str,
        organism: str,
        do_basecalling: bool,
        do_nanotel: bool,
        non_pod5_trim_status: str = "auto",
        bam_is_aligned=None,
        bam_has_modifications=None,
        methylation_type: str = "None",
        chromosome_mapping: bool = False,
        nanotel_mapping: bool = False,
        summary_only: bool = False,
        tvr_mode: str = "None",
        tvr_manual: str = "",
        allow_mismatch: bool = False,
        read_length: str = "",
        max_distance_edge: str = "",
        max_telomere_start: str = "",
        min_density_threshold: str = "",
        short_telomere_threshold: str = "",
        config_data=None,
        log_cb=None,
        stop_cb=None,
        report_cb=None,
) -> tuple[int, str]:
    """Run the selected workflow and return a WorkerThread status tuple.

    Args:
        trial_name: str; run name used for output directories and logs. Default: None.
        pod5_path: str; pod5 path. Default: ''.
        fastq_path: str; fastq path. Default: ''.
        bam_path: str; bam path. Default: ''.
        project_path: str; project path. Default: ''.
        do_post_analysis: bool; whether to recalculate an existing project. Default: False.
        output_dir: str; directory for generated outputs.
        organism: str; organism label selecting reference and analysis defaults.
        do_basecalling: bool; whether the run includes basecalling.
        do_nanotel: bool; whether the run includes NanoTel detection.
        non_pod5_trim_status: str; trimming state of the original BAM or FASTQ reads. Default: 'auto'.
        bam_is_aligned: Whether the selected BAM already contains alignments. Default: None.
        bam_has_modifications: Whether the BAM contains modified-base tags. Default: None.
        methylation_type: str; selected modified-base analysis mode. Default: 'None'.
        chromosome_mapping: bool; whether reference alignment is selected in the basecalling options. Default: False.
        nanotel_mapping: bool; whether chromosome mapping is selected for NanoTel analysis. Default: False.
        summary_only: bool; whether to omit individual-read pages from the report. Default: False.
        tvr_mode: str; selected TVR configuration mode. Default: 'None'.
        tvr_manual: str; user-entered TVR motifs. Default: ''.
        allow_mismatch: bool; whether one mismatch is allowed in repeat searches. Default: False.
        read_length: str; read-length value in base pairs. Default: ''.
        max_distance_edge: str; required read margin in base pairs. Default: ''.
        max_telomere_start: str; latest allowed telomere start in base pairs. Default: ''.
        min_density_threshold: str; minimum repeat density entered in the GUI. Default: ''.
        short_telomere_threshold: str; short-telomere cutoff entered in base pairs. Default: ''.
        config_data: Configuration snapshot supplied for this run. Default: None.
        log_cb: Callback receiving workflow log messages. Default: None.
        stop_cb: Callback reporting whether cancellation was requested. Default: None.
        report_cb: Callback receiving the completed dashboard path. Default: None.

    Returns:
        Status/message tuple: zero for success and nonzero for failure.
    """
    run_started_at = time.monotonic()
    log = _make_log_callback(log_cb)
    check_cancelled = _make_cancel_checker(stop_cb)

    if do_post_analysis:
        return _run_post_analysis(
            project_path=project_path, output_dir=output_dir, organism=organism,
            summary_only=summary_only, read_length=read_length,
            max_telomere_start=max_telomere_start, density=min_density_threshold,
            short_cutoff=short_telomere_threshold, config_data=config_data,
            trim_status=non_pod5_trim_status,
            log=log, check_cancelled=check_cancelled, stop_cb=stop_cb, report_cb=report_cb,
        )

    check_cancelled()
    _log_banner(log, "SETTING UP WORKFLOW", "Preparing paths, settings, and tools")

    analysis_flags = _derive_analysis_flags(
        bam_path=bam_path,
        bam_is_aligned=bam_is_aligned,
        bam_has_modifications=bam_has_modifications,
        methylation_type=methylation_type,
        chromosome_mapping=chromosome_mapping,
        nanotel_mapping=nanotel_mapping,
    )
    context = _setup_pipeline_context(
        output_dir=output_dir,
        organism=organism,
        log=log,
        do_basecalling=do_basecalling,
        do_nanotel=do_nanotel,
        bam_path=bam_path,
        nanotel_mapping=analysis_flags["nanotel_mapping"],
        align_during_basecalling=analysis_flags["align_during_basecalling"],
        config_data=config_data,
    )

    context.command_executor.stop_callback = stop_cb
    check_cancelled()

    input_trim_status = non_pod5_trim_status
    if pod5_path:
        input_trim_status = _resolve_pod5_trim_status(context.config_manager)

    _apply_gui_config_overrides(
        context,
        organism=organism,
        methylation_type=methylation_type,
        non_pod5_trim_status=input_trim_status,
        summary_only=summary_only,
        tvr_mode=tvr_mode,
        tvr_manual=tvr_manual,
        allow_mismatch=allow_mismatch,
        read_length=read_length,
        max_distance_edge=max_distance_edge,
        max_telomere_start=max_telomere_start,
        min_density_threshold=min_density_threshold,
        short_telomere_threshold=short_telomere_threshold,
    )
    nanotel_params = context.config_manager.get_nanotel_params()
    log(f"Input trimming: {input_trim_status}; latest telomere start and edge distance: "
        f"{nanotel_params.get('max_telomere_start')} bp")

    operator = WorkflowOperator(context=context)
    _log_bam_state(log, bam_path, bam_is_aligned, bam_has_modifications)

    result = _dispatch_workflow(
        operator=operator,
        context=context,
        pod5_path=pod5_path,
        fastq_path=fastq_path,
        bam_path=bam_path,
        organism=organism,
        do_basecalling=do_basecalling,
        do_nanotel=do_nanotel,
        log=log,
        check_cancelled=check_cancelled,
        has_methylation=analysis_flags["has_methylation"],
        align_during_basecalling=analysis_flags["align_during_basecalling"],
        nanotel_mapping=analysis_flags["nanotel_mapping"],
        bam_is_aligned=bam_is_aligned,
    )
    if result is None:
        return (1, "No workflow selected")

    check_cancelled()
    # The shared workflow publishes reports once. The GUI only opens the result.
    if result and do_nanotel and report_cb:
        analysis = operator.get_result('r_analyzer')
        report_path = analysis.get_output('dashboard') if analysis else None
        if report_path:
            report_cb(str(report_path))
    return _finish_pipeline_run(result, run_started_at, context, log)


def _make_log_callback(log_cb):
    """Return a logger that is safe when no GUI callback is attached.

    Args:
        log_cb: Callback receiving workflow log messages.

    Returns:
        Callable that forwards progress text to the configured log destination.
    """
    def log(msg: str):
        """Log.

        Args:
            msg: str; progress message text.

        Returns:
            None.
        """
        if log_cb:
            log_cb(msg)
    return log


def _make_cancel_checker(stop_cb):
    """Return the cancellation hook used before expensive workflow steps.

    Args:
        stop_cb: Callback reporting whether cancellation was requested.

    Returns:
        Callable that raises WorkflowCancelled when cancellation is requested.
    """
    def check_cancelled():
        """Check cancelled.

        Inputs:
            None.

        Returns:
            None.
        """
        if stop_cb and stop_cb():
            raise WorkflowCancelled()
    return check_cancelled


def _log_banner(log, title: str, subtitle=None) -> None:
    """Write a consistent, easy-to-scan stage banner to the GUI log.

    Args:
        log: Callback receiving user-visible progress messages.
        title: str; displayed title.
        subtitle: Secondary displayed text. Default: None.

    Returns:
        None.
    """
    log(title.capitalize())
    if subtitle:
        log(subtitle)


def _setup_pipeline_context(
        *,
        output_dir: str,
        organism: str,
        log,
        do_basecalling: bool,
        do_nanotel: bool,
        bam_path: str,
        nanotel_mapping: bool,
        align_during_basecalling: bool,
        config_data=None,
):
    """Create workflow context in a new timestamped run folder.

    Args:
        output_dir: str; directory for generated outputs.
        organism: str; organism label selecting reference and analysis defaults.
        log: Callback receiving user-visible progress messages.
        do_basecalling: bool; whether the run includes basecalling.
        do_nanotel: bool; whether the run includes NanoTel detection.
        bam_path: str; bam path.
        nanotel_mapping: bool; whether chromosome mapping is selected for NanoTel analysis.
        align_during_basecalling: bool; whether Dorado should align reads while basecalling.
        config_data: Configuration snapshot supplied for this run. Default: None.

    Returns:
        WorkflowContext containing the new run configuration and resources.
    """
    base_dir = _resolve_base_output_dir(output_dir)
    trial_name = _build_run_folder_name(base_dir)
    context = setup_context(
        trial_name=trial_name,
        base_output_dir=base_dir,
        config_path=None,
        organism=organism,
        log_callback=log,
        config_data=config_data,
    )

    log(f"Results will be saved under: {context.path_manager.get_results_dir_path()}")
    context.path_manager.reset_generated_outputs(
        include_results=True,
        include_basecalling_outputs=do_basecalling,
        include_fastq_outputs=do_basecalling or bool(do_nanotel and bam_path),
        include_aligned_outputs=align_during_basecalling or nanotel_mapping,
        include_mapping_outputs=nanotel_mapping,
    )
    log("Output directories initialized")
    return context


def _build_run_folder_name(base_dir: str) -> str:
    """Return a unique GUI run folder name with a timestamp suffix.

    Args:
        base_dir: str; base dir.

    Returns:
        Timestamped run name with a suffix when necessary to avoid collisions.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    trial_name = f"{APP_OUTPUT_FOLDER}_{timestamp}"
    base_path = Path(base_dir)

    if not (base_path / trial_name).exists():
        return trial_name

    index = 1
    while (base_path / f"{trial_name}_{index:02d}").exists():
        index += 1
    return f"{trial_name}_{index:02d}"


def _resolve_base_output_dir(output_dir: str) -> str:
    """Use the selected directory as the parent of the new timestamped run.

    Folder names do not imply navigation: even an existing run or a directory
    named results/processing is an explicit user-selected destination.

    Args:
        output_dir: str; directory for generated outputs.

    Returns:
        Expanded output-directory path as a string.
    """
    return str(Path(output_dir).expanduser())



def _derive_analysis_flags(
        *,
        bam_path: str,
        bam_is_aligned,
        bam_has_modifications,
        methylation_type: str,
        chromosome_mapping: bool,
        nanotel_mapping: bool,
) -> dict:
    """Translate GUI state and BAM inspection into workflow flags.

    Args:
        bam_path: str; bam path.
        bam_is_aligned: Whether the selected BAM already contains alignments.
        bam_has_modifications: Whether the BAM contains modified-base tags.
        methylation_type: str; selected modified-base analysis mode.
        chromosome_mapping: bool; whether reference alignment is selected in the basecalling options.
        nanotel_mapping: bool; whether chromosome mapping is selected for NanoTel analysis.

    Returns:
        Resolved flags for methylation and alignment/mapping steps.
    """
    if bam_path:
        # BAM modifications only count when alignment is already present.
        # Otherwise the BAM still needs mapping before methylation can run.
        has_methylation = bool(bam_is_aligned and bam_has_modifications)
        nanotel_mapping = nanotel_mapping or bool(bam_is_aligned)
    else:
        has_methylation = str(methylation_type or "").strip().lower() != "none"

    return {
        "has_methylation": has_methylation,
        "align_during_basecalling": chromosome_mapping,
        "nanotel_mapping": nanotel_mapping,
    }


def _apply_gui_config_overrides(
        context,
        *,
        organism: str,
        methylation_type: str,
        non_pod5_trim_status: str,
        summary_only: bool,
        tvr_mode: str,
        tvr_manual: str,
        allow_mismatch: bool,
        read_length: str,
        max_distance_edge: str,
        max_telomere_start: str,
        min_density_threshold: str,
        short_telomere_threshold: str,
) -> None:
    """Apply advanced GUI settings to workflow configuration.

    Args:
        context: Shared workflow configuration, paths, logger and command executor.
        organism: str; organism label selecting reference and analysis defaults.
        methylation_type: str; selected modified-base analysis mode.
        non_pod5_trim_status: str; trimming state of the original BAM or FASTQ reads.
        summary_only: bool; whether to omit individual-read pages from the report.
        tvr_mode: str; selected TVR configuration mode.
        tvr_manual: str; user-entered TVR motifs.
        allow_mismatch: bool; whether one mismatch is allowed in repeat searches.
        read_length: str; read-length value in base pairs.
        max_distance_edge: str; required read margin in base pairs.
        max_telomere_start: str; latest allowed telomere start in base pairs.
        min_density_threshold: str; minimum repeat density entered in the GUI.
        short_telomere_threshold: str; short-telomere cutoff entered in base pairs.

    Returns:
        None.
    """
    basecalling_overrides = _build_basecalling_overrides(methylation_type)
    if basecalling_overrides:
        context.config_manager.update_basecalling_params(basecalling_overrides)

    nanotel_defaults = context.config_manager.get_nanotel_params()

    max_telomere_start = _resolve_telomere_start(
        nanotel_defaults, max_telomere_start, non_pod5_trim_status
    )
    max_distance_edge = max_telomere_start

    nanotel_overrides = _build_nanotel_overrides(
        context.config_manager,
        organism=organism,
        summary_only=summary_only,
        tvr_mode=tvr_mode,
        tvr_manual=tvr_manual,
        allow_mismatch=allow_mismatch,
        read_length=read_length,
        max_distance_edge=max_distance_edge,
        max_telomere_start=max_telomere_start,
        min_density_threshold=min_density_threshold,
        short_telomere_threshold=short_telomere_threshold,
    )
    if nanotel_overrides:
        context.config_manager.update_nanotel_params(nanotel_overrides)
    context.config_manager.update_nanotel_params({"input_trim_status": non_pod5_trim_status})


def _log_bam_state(log, bam_path: str, bam_is_aligned, bam_has_modifications) -> None:
    """Log automatic BAM alignment/modification inspection.

    Args:
        log: Callback receiving user-visible progress messages.
        bam_path: str; bam path.
        bam_is_aligned: Whether the selected BAM already contains alignments.
        bam_has_modifications: Whether the BAM contains modified-base tags.

    Returns:
        None.
    """
    if not bam_path:
        return

    alignment_state = (
        "aligned" if bam_is_aligned is True
        else "not aligned" if bam_is_aligned is False
        else "unknown alignment"
    )
    modification_state = (
        "with modifications" if bam_has_modifications is True
        else "without modifications" if bam_has_modifications is False
        else "unknown modifications"
    )
    log(f"BAM input marked as {alignment_state}, {modification_state}")


def _dispatch_workflow(
        *,
        operator,
        context,
        pod5_path: str,
        fastq_path: str,
        bam_path: str,
        organism: str,
        do_basecalling: bool,
        do_nanotel: bool,
        log,
        check_cancelled,
        has_methylation: bool,
        align_during_basecalling: bool,
        nanotel_mapping: bool,
        bam_is_aligned,
):
    """Choose the workflow branch requested by the GUI checkboxes.

    Args:
        operator: WorkflowOperator coordinating the shared processors.
        context: Shared workflow configuration, paths, logger and command executor.
        pod5_path: str; pod5 path.
        fastq_path: str; fastq path.
        bam_path: str; bam path.
        organism: str; organism label selecting reference and analysis defaults.
        do_basecalling: bool; whether the run includes basecalling.
        do_nanotel: bool; whether the run includes NanoTel detection.
        log: Callback receiving user-visible progress messages.
        check_cancelled: Callback raising when workflow cancellation is requested.
        has_methylation: bool; whether downstream processing requires modification tags.
        align_during_basecalling: bool; whether Dorado should align reads while basecalling.
        nanotel_mapping: bool; whether chromosome mapping is selected for NanoTel analysis.
        bam_is_aligned: Whether the selected BAM already contains alignments.

    Returns:
        Workflow success flag, or None when no execution path is selected.
    """
    if do_basecalling and do_nanotel:
        return _run_full_pipeline(
            operator,
            context,
            pod5_path,
            organism,
            log,
            check_cancelled,
            has_methylation,
            align_during_basecalling,
            nanotel_mapping=nanotel_mapping,
        )

    if do_basecalling:
        return _run_basecalling_only(
            operator,
            pod5_path,
            organism,
            log,
            check_cancelled,
            align_during_basecalling,
        )

    if do_nanotel:
        return _run_nanotel_only(
            operator,
            fastq_path,
            bam_path,
            organism,
            log,
            check_cancelled,
            has_methylation,
            nanotel_mapping,
            bam_is_aligned,
        )

    return None


def _finish_pipeline_run(result, run_started_at: float, context, log) -> tuple[int, str]:
    """Convert workflow success/failure into the WorkerThread return format.

    Args:
        result: Result produced by the preceding operation.
        run_started_at: float; monotonic timestamp captured when the run started.
        context: Shared workflow configuration, paths, logger and command executor.
        log: Callback receiving user-visible progress messages.

    Returns:
        Status/message tuple: zero for success and nonzero for failure.
    """
    if result:
        elapsed_seconds = time.monotonic() - run_started_at
        failed = context.barcode_manager.get_failed_barcodes('nanotel')
        message = (f"Workflow completed with warnings: NanoTel failed for {', '.join(failed)}"
                   if failed else "Workflow completed successfully")
        log(message)
        log(f"Total run time: {elapsed_seconds:.1f}s")
        log(f"Results: {context.path_manager.get_results_dir_path()}")
        return (0, message)

    log("PIPELINE FAILED")
    return (1, "Pipeline execution failed")


def _run_basecalling_only(
        operator,
        pod5_path,
        organism,
        log,
        check_cancelled,
        align_during_basecalling: bool = False,
):
    """Execute only the basecalling workflow.

    Args:
        operator: WorkflowOperator coordinating the shared processors.
        pod5_path: Pod5 path.
        organism: Organism label selecting reference and analysis defaults.
        log: Callback receiving user-visible progress messages.
        check_cancelled: Callback raising when workflow cancellation is requested.
        align_during_basecalling: bool; whether Dorado should align reads while basecalling. Default: False.

    Returns:
        True when basecalling succeeds; False on failure or missing prerequisites.
    """
    check_cancelled()

    if not pod5_path:
        log("POD5 Workflow selected but no POD5 path provided.")
        return False

    return operator.run_basecalling(
        pod5_path,
        organism=organism,
        align_during_basecalling=align_during_basecalling,
    )


def _run_nanotel_only(
        operator,
        fastq_path,
        bam_path,
        organism,
        log,
        check_cancelled,
        has_methylation: bool = False,
        run_mapping: bool = False,
        bam_is_aligned: bool = False,
):
    """Run NanoTel from FASTQ or BAM input.

    Args:
        operator: WorkflowOperator coordinating the shared processors.
        fastq_path: Fastq path.
        bam_path: Bam path.
        organism: Organism label selecting reference and analysis defaults.
        log: Callback receiving user-visible progress messages.
        check_cancelled: Callback raising when workflow cancellation is requested.
        has_methylation: bool; whether downstream processing requires modification tags. Default: False.
        run_mapping: bool; whether to run chromosome mapping. Default: False.
        bam_is_aligned: bool; whether the selected BAM already contains alignments. Default: False.

    Returns:
        True when the NanoTel workflow succeeds; False on failure.
    """
    check_cancelled()
    input_file = fastq_path if fastq_path else bam_path
    if not input_file:
        log("FASTQ/BAM input required for NanoTel.")
        return False

    return operator.run_nanotel_workflow(
        input_file,
        organism=organism,
        run_mapping=run_mapping,
        has_methylation=has_methylation,
        bam_is_aligned=bool(bam_path and bam_is_aligned),
    )


def _run_full_pipeline(
        operator,
        context,
        pod5_path,
        organism,
        log,
        check_cancelled,
        methylation_enabled: bool = False,
        align_during_basecalling: bool = False,
        nanotel_mapping: bool = False,
):
    """Execute the full POD5 to NanoTel workflow.

    Args:
        operator: WorkflowOperator coordinating the shared processors.
        context: Shared workflow configuration, paths, logger and command executor.
        pod5_path: Pod5 path.
        organism: Organism label selecting reference and analysis defaults.
        log: Callback receiving user-visible progress messages.
        check_cancelled: Callback raising when workflow cancellation is requested.
        methylation_enabled: bool; whether modified-base analysis is enabled. Default: False.
        align_during_basecalling: bool; whether Dorado should align reads while basecalling. Default: False.
        nanotel_mapping: bool; whether chromosome mapping is selected for NanoTel analysis. Default: False.

    Returns:
        True when the complete POD5 workflow succeeds; False on failure.
    """
    check_cancelled()

    return operator.run_pod5_workflow(
        pod5_path,
        organism=organism,
        methylation_enabled=methylation_enabled,
        align_during_basecalling=align_during_basecalling,
        run_mapping=nanotel_mapping,
    )


def _build_basecalling_overrides(methylation_type: str) -> dict:
    """Convert GUI methylation selection into Dorado basecalling overrides.

    Args:
        methylation_type: str; selected modified-base analysis mode.

    Returns:
        Basecalling parameter overrides for the selected modification mode.
    """
    mode = (methylation_type or "").strip().lower()

    if mode == "none":
        return {"modified_bases": ""}

    if mode == "5mcpg":
        return {"modified_bases": "5mCG"}

    if mode == "5mcpg + 5hmcpg":
        return {"modified_bases": "5mCG_5hmCG"}

    return {}


def _build_nanotel_overrides(
        config_manager,
        *,
        organism: str,
        summary_only: bool,
        tvr_mode: str,
        tvr_manual: str,
        allow_mismatch: bool,
        read_length: str,
        max_distance_edge: str,
        max_telomere_start: str,
        min_density_threshold: str,
        short_telomere_threshold: str,
) -> dict:
    """Convert GUI NanoTel advanced options into NanoTel overrides.

    Args:
        config_manager: Manager providing effective workflow settings.
        organism: str; organism label selecting reference and analysis defaults.
        summary_only: bool; whether to omit individual-read pages from the report.
        tvr_mode: str; selected TVR configuration mode.
        tvr_manual: str; user-entered TVR motifs.
        allow_mismatch: bool; whether one mismatch is allowed in repeat searches.
        read_length: str; read-length value in base pairs.
        max_distance_edge: str; required read margin in base pairs.
        max_telomere_start: str; latest allowed telomere start in base pairs.
        min_density_threshold: str; minimum repeat density entered in the GUI.
        short_telomere_threshold: str; short-telomere cutoff entered in base pairs.

    Returns:
        Validated NanoTel parameter overrides supplied by the GUI.
    """
    overrides = {"summary_only": bool(summary_only)}

    short_threshold = _parse_int(short_telomere_threshold)
    if short_threshold is not None:
        if short_threshold <= 0:
            raise ValueError("Short telomere threshold must be greater than zero")
        overrides["short_telomere_threshold_bp"] = short_threshold

    density = _parse_float(min_density_threshold)
    if density is not None:
        overrides["min_density"] = density
        overrides["density_threshold"] = density

    max_start = _parse_int(max_telomere_start)
    if max_start is not None:
        overrides["max_telomere_start"] = max_start

    if max_start is not None:
        overrides["max_edge_distance"] = max_start

    read_length_value = _parse_int(read_length)
    if read_length_value is not None:
        overrides["read_length"] = read_length_value

    if isinstance(tvr_mode, (set, list, tuple)):
        modes = {str(mode).strip().lower() for mode in tvr_mode}
    else:
        mode_text = str(tvr_mode or "").strip().lower()
        modes = {
            mode.strip()
            for mode in mode_text.replace(",", "+").split("+")
            if mode.strip() and mode.strip() != "none"
        }

    tvr_patterns = []
    if "use preset" in modes:
        tvr_patterns.extend(config_manager.get_tvr_patterns(organism))
    if "tsq1" in modes:
        tvr_patterns.append(config_manager.get_tsq1_pattern())
    if "enter manual" in modes or "manual" in modes:
        tvr_patterns.extend(_parse_patterns(tvr_manual))

    canonical = config_manager.config["nanotel"]["telomere_pattern"].upper()
    validate_tvr_patterns(tvr_patterns, canonical)

    # Preserve selection order while removing patterns duplicated across modes.
    overrides["tvr_patterns"] = list(dict.fromkeys(tvr_patterns))
    # The checkbox allows one mismatch for both the regular telomere pattern
    # and any selected TVR patterns. Preset ignores it and uses exact matches.
    max_mismatch = (
        0 if "use preset" in modes else int(bool(allow_mismatch))
    )
    overrides["max_mismatch"] = max_mismatch

    return overrides


def _parse_int(value: str):
    """Safely parse an integer from a GUI string field.

    Args:
        value: str; value to inspect, convert or format.

    Returns:
        Parsed integer, or None when no value was supplied.
    """
    value = str(value or "").strip()
    if not value:
        return None
    return int(value)


def _parse_float(value: str):
    """Safely parse a floating-point value from a GUI string field.

    Args:
        value: str; value to inspect, convert or format.

    Returns:
        Parsed floating-point value, or None when no value was supplied.
    """
    value = str(value or "").strip()
    if not value:
        return None
    return float(value)


def _parse_patterns(value: str) -> list:
    """Normalize comma-, semicolon- or whitespace-separated motifs into a list.

    Args:
        value: str; value to inspect, convert or format.

    Returns:
        Nonempty motif strings normalized to uppercase.
    """
    return parse_tvr_patterns(value)


def _resolve_pod5_trim_status(config_manager):
    """Infer the final read state from both Dorado stages for POD5 inputs."""
    basecalling = config_manager.get_basecalling_params()
    demuxing = config_manager.get_demuxing_params()
    return "untrimmed" if (basecalling.get("no_trim", True)
                           and demuxing.get("no_trim", True)) else "trimmed"


def _run_post_analysis(**kwargs):
    """Adapt GUI callbacks and context creation to shared saved-project reanalysis."""
    from dorado_workflow.operators.reanalysis import run_reanalysis
    return run_reanalysis(context_factory=_setup_pipeline_context, **kwargs)
