"""Write NanoTel CSV results to Excel without changing analysis values."""
import re
from pathlib import Path
from typing import Optional

def barcode_from_summary_filename(filename: str) -> Optional[str]:
    """Return a normalized barcode from a CSV filename, or None if absent.

    Args:
        filename: str; source filename used to extract a barcode label.

    Returns:
        Normalized barcode label, or None for an unrecognized filename.
    """
    match = re.search(r"barcode\s*0*(\d+)", filename, re.IGNORECASE)
    if not match:
        match = re.search(r"(?:^|[_-])bc\s*0*(\d+)", filename, re.IGNORECASE)
    return f"barcode{int(match.group(1)):02d}" if match else None


class NanoTelWorkbookWriter:
    """Write visible barcode/read tables with the shared streaming exporter.

    Source CSVs are retained; the workflow decides when cleanup is safe.
    """

    def __init__(self, source_dir: Path, results_dir: Path,
                 short_telomere_threshold_bp: int = 2000):
        """Use CSVs in source_dir and save the workbook in results_dir.

        The threshold is retained for compatibility; source analysis settings
        determine the displayed cutoff. This writer does not filter reads.

        Args:
            source_dir: Path; directory containing existing source artifacts.
            results_dir: Path; results directory for the current run.
            short_telomere_threshold_bp: int; strict short-telomere cutoff in base pairs. Default: 2000.

        Returns:
            None; initializes the instance.
        """
        self.source_dir = source_dir
        self.results_dir = results_dir
        self.short_telomere_threshold_bp = short_telomere_threshold_bp

    def write(self, run=None, comparisons=None, check_cancelled=None, progress=None) -> Path:
        """Return the saved workbook path, preserving CSV values and sheet order.

        Raise if raw summaries are missing or duplicate barcode names exist.
        Replace the final workbook only after the temporary file is saved.

        Args:
            run: Imported run model containing barcodes, reads and source evidence. Default: None.
            comparisons: Precomputed report comparisons; reused when supplied. Default: None.

        Returns:
            Path to the completed workbook.
        """
        check_cancelled = check_cancelled or (lambda: None)
        check_cancelled()
        owns_run = run is None
        if owns_run:
            from ..interactive.importers import import_results
            run = import_results(self.source_dir.parent, progress=progress)
        try:
            if not run.barcodes:
                raise FileNotFoundError(f'No NanoTel source barcodes found in {self.source_dir}')
            from .dashboard_workbook import write_dashboard_workbook
            return write_dashboard_workbook(run, self.results_dir / 'nanotel_summary.xlsx',
                self.source_dir.parent, comparisons=comparisons,
                check_cancelled=check_cancelled, progress=progress)
        finally:
            if owns_run and getattr(run, '_track_store', None) is not None:
                run._track_store.close()
