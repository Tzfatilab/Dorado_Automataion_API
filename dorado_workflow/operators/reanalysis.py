"""Shared saved-project reanalysis for the GUI and command-line adapters."""
from pathlib import Path
from dorado_workflow.operators.workflow_operator import WorkflowOperator


def _resolve_telomere_start(nanotel_params, requested_start, trim_status):
    """Apply the same trimming adjustment in fresh and recalculation runs.

    Args:
        nanotel_params: Effective NanoTel settings, including filtering defaults.
        requested_start: Requested latest telomere start in base pairs.
        trim_status: Original read trimming state: trimmed, untrimmed or auto.

    Returns:
        Effective telomere-start threshold as text, adjusted for trimming state.
    """
    trimmed_start_default = nanotel_params.get("display_max_edge_distance", 50)
    untrimmed_start_default = nanotel_params.get("untrimmed_max_telomere_start", 134)
    if trim_status == "untrimmed":
        return str(untrimmed_start_default)
    # Undo the automatic untrimmed adjustment when switching back to trimmed.
    if trim_status == "trimmed" and str(requested_start).strip() == str(untrimmed_start_default):
        return str(trimmed_start_default)
    return str(requested_start).strip() or str(nanotel_params.get("max_telomere_start", trimmed_start_default))


def run_reanalysis(*, project_path, output_dir, organism, summary_only, read_length,
                       max_telomere_start, density, short_cutoff, config_data,
                       log, check_cancelled, stop_cb, report_cb, context_factory, trim_status="auto",
                       source=None, adjust_start_for_trimming=True):
    """Use the same R filtering/mapping and report writers as a normal run.

    Args:
        project_path: Project path.
        output_dir: Directory for generated outputs.
        organism: Organism label selecting reference and analysis defaults.
        summary_only: Whether to omit individual-read pages from the report.
        read_length: Read-length value in base pairs.
        max_telomere_start: Latest allowed telomere start in base pairs.
        density: Minimum repeat density as a fraction.
        short_cutoff: Short-telomere cutoff in base pairs.
        config_data: Configuration snapshot supplied for this run.
        log: Callback receiving user-visible progress messages.
        check_cancelled: Callback raising when workflow cancellation is requested.
        stop_cb: Callback reporting whether cancellation was requested.
        report_cb: Callback receiving the completed dashboard path.
        context_factory: Adapter creating a fresh workflow context for CLI or GUI.
        source: Optional already inspected source project.
        adjust_start_for_trimming: Apply the GUI trimming-based start adjustment.
            CLI thresholds instead use explicit values or the saved threshold.
        trim_status: Original read trimming state: trimmed, untrimmed or auto. Default: 'auto'.

    Returns:
        Status/message tuple describing recalculation success or failure.
    """
    from dorado_workflow.processors.project_sources import ProjectSources
    import json
    check_cancelled()
    source = source or ProjectSources.inspect(project_path)
    # Recalculate preserves the original analysis stages. The fresh-run mapping
    # checkbox cannot enable alignment or disable refiltering saved mapping.
    mapping = bool(source.settings.get("run_mapping_analysis", False))
    log("Reanalyze: refiltering saved alignments; no new alignment will run."
        if mapping else "Reanalyze: telomere filtering only; the original run had no mapping stage.")
    organism = source.organism
    if organism.startswith('reference_'):
        from copy import deepcopy
        from dorado_workflow.managers.config_manager import ConfigManager
        config_data = deepcopy(config_data or ConfigManager().config)
        # Recalculation can outlive removal of the local FASTA registration.
        # It reuses saved measurements and never requires a new alignment.
        config_data.setdefault('organism_specific', {}).setdefault(organism, {'nanotel': dict(source.params)})
    from dorado_workflow.utils.source_discovery import RECALCULATED_FOLDER
    base = Path(output_dir or source.root / RECALCULATED_FOLDER).expanduser().resolve()
    context = context_factory(output_dir=str(base), organism=organism, log=log,
        do_basecalling=False, do_nanotel=True, bam_path="", nanotel_mapping=mapping,
        align_during_basecalling=False, config_data=config_data)
    if not organism:
        context.config_manager.clear_organism_for_recalculation()
    elif organism.startswith('reference_') and source.settings.get('reference_name'):
        context.config_manager.config['paths'].setdefault('reference_names', {})[organism] = source.settings['reference_name']
    context.command_executor.stop_callback = stop_cb
    params = dict(context.config_manager.get_nanotel_params())
    params.update(source.params)
    params["include_km"] = source.includes_km
    params["source_detection_settings"] = source.params.get("source_detection_settings", dict(source.params))
    # Only post-detection thresholds may change. Detection options come from
    # the source snapshot, never the current GUI TVR/mismatch controls.
    for key in ("input_dir", "output_dir"):
        params.pop(key, None)
    params["summary_only"] = bool(summary_only)
    if adjust_start_for_trimming:
        max_telomere_start = _resolve_telomere_start(params, max_telomere_start, trim_status)
    else:
        max_telomere_start = str(max_telomere_start).strip() or str(params['max_telomere_start'])
    params["input_trim_status"] = trim_status
    log(f"Post-analysis trimming: {trim_status}; latest telomere start and edge distance: {max_telomere_start} bp")
    for key, value, parse_value in (("min_read_length", read_length, int),
                                 ("max_telomere_start", max_telomere_start, int),
                                 ("density_threshold", density, float),
                                 ("short_telomere_threshold_bp", short_cutoff, int)):
        if str(value).strip():
            params[key] = parse_value(value)
    params["read_length"] = params.get("min_read_length")
    params["max_edge_distance"] = params["max_telomere_start"]
    params["min_density"] = params["density_threshold"]
    context.config_manager.config.setdefault("r_analysis", {})["run_nanotel_analysis"] = True
    context.config_manager.update_nanotel_params(params)
    reports = context.path_manager.get_reports_dir_path()
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "post_analysis_source.json").write_text(json.dumps({"source_project": str(source.root),
        "source_workbook": str(source.workbook) if source.workbook else None,
        "original_detection_settings": params["source_detection_settings"], "post_analysis_settings": params}, indent=2), encoding="utf-8")
    log("Post-analysis: restoring original before-filter NanoTel populations; TVR and mismatch settings are locked.")
    operator = WorkflowOperator(context=context)
    result = operator.run_post_analysis(source=source, check_cancelled=check_cancelled,
                                       run_mapping=mapping)
    if result is None:
        return (1, "Post-analysis failed; original project was not modified. Inspect the run log.")
    dashboard = result.get_output('dashboard')
    if dashboard is None or not dashboard.is_file():
        return (1, "Post-analysis finished without a dashboard; inspect the run log.")
    if report_cb:
        report_cb(str(dashboard))
    log("Post-analysis complete: " + str(dashboard))
    return (0, "Your updated dashboard and Excel workbook are ready.")
