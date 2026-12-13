"""Publish run reports and finalize retained files in workflow order.

Renderers build presentation content; this service owns the sequence of source
organization, HTML/Excel publication, verified cleanup and native-data archiving.
"""
from pathlib import Path
from contextlib import ExitStack
from dorado_workflow.reports.interactive.importers import import_results
from dorado_workflow.reports.overview.comparisons import comparison_data
from dorado_workflow.reports.overview.dashboard import render_screen


def publish_run_report(results, nanotel_directory, progress=None, check_cancelled=None):
    """Save a self-contained dashboard.html directly under NanoTel.

    Source provenance and links to barcode reports are embedded in the HTML.
    Native barcode exports are grouped under supporting_data; recalculations
    keep references to their original read details without copying them.

    Args:
        results: Results directory or collected processing results.
        nanotel_directory: Nanotel directory.

    Returns:
        Path to the completed run dashboard.
    """
    from dorado_workflow.reports.storage.layout import prepare_run_report, organize_barcode_reports
    from dorado_workflow.reports.storage.archive import pack_details
    from time import perf_counter
    check_cancelled = check_cancelled or (lambda: None)
    report_progress = progress or (lambda message: None)
    def progress(message):
        check_cancelled()
        report_progress(message)
    from dorado_workflow.reports.exports.barcode_summary_pdf import validate_pdf_dependencies
    check_cancelled()
    validate_pdf_dependencies()
    started = perf_counter()
    progress("Dashboard: discovering saved report sources")
    organize_barcode_reports(nanotel_directory)
    is_recalculated_run = (Path(results) / 'reports' / 'post_analysis_source.json').is_file()
    if not is_recalculated_run:
        from dorado_workflow.reports.storage.layout import organize_supporting_data
        organize_supporting_data(nanotel_directory)
    # Import and embed saved plots while the archive contents are available.
    from dorado_workflow.reports.storage.html_stream import TrackSpool
    with ExitStack() as resources, TrackSpool(check_cancelled) as tracks:
        run = import_results(results, progress=progress)
        if getattr(run, '_track_store', None) is not None:
            resources.callback(run._track_store.close)
        progress(f"Dashboard: saved data loaded in {perf_counter()-started:.1f}s; building charts and HTML")
        started = perf_counter()
        comparisons = comparison_data(run)
        page = render_screen(run, results_root=results, comparisons=comparisons, track_sink=tracks.add)
        destination, page = prepare_run_report(nanotel_directory, run, page)
        tracks.publish(destination, page)
        from .report_cleanup import cleanup_legacy_reports
        cleanup_legacy_reports(nanotel_directory, page)
        progress(f"Dashboard: HTML saved in {perf_counter()-started:.1f}s; writing unified Excel")
        del page
        # Native tracks have now been published. The shared lightweight table
        # rows and compact aggregates suffice for Excel; do not carry millions
        # of window/hit dictionaries into workbook serialization.
        from dorado_workflow.reports.interactive.models import unavailable, Availability
        for barcode in run.barcodes:
            for read in barcode.reads:
                for kind in ('motifs', 'density'):
                    read.tracks[kind] = unavailable('Detailed tracks retained in native exports', Availability.NOT_EXPORTED)
        if getattr(run, '_track_store', None) is not None:
            run._track_store.close()
            run._track_store = None
        started = perf_counter()
        from dorado_workflow.reports.exports.dashboard_workbook import write_dashboard_workbook
        write_dashboard_workbook(run, Path(nanotel_directory) / "nanotel_results.xlsx", results, comparisons=comparisons, progress=progress, check_cancelled=check_cancelled)
        progress(f"Dashboard: Excel saved in {perf_counter()-started:.1f}s; verifying retained sources")
    from dorado_workflow.reports.storage.source_archive import pack_sources
    pack_sources(results, check_cancelled)
    progress("Dashboard: source verification complete")
    # Recalculation references original details. Only native detection exports
    # belong in a new archive; never repack source details for a recalculation.
    if not is_recalculated_run:
        # Archive only after a complete dashboard has been saved successfully.
        from dorado_workflow.utils.source_discovery import barcode_directories
        for barcode_directory in barcode_directories(nanotel_directory):
            if barcode_directory.is_dir():
                pack_details(barcode_directory)
    from .report_cleanup import cleanup_empty_report_folders
    cleanup_empty_report_folders(nanotel_directory)
    return destination
