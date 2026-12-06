"""Workbook serialization with cooperative cancellation and explicit ZIP cleanup."""
from zipfile import ZipFile, ZIP_DEFLATED
from openpyxl.writer.excel import ExcelWriter
from dorado_workflow.utils.cancellation import CancellableWriter


def save_cancellable(workbook, stream, check_cancelled):
    """Close the ZIP archive before its temporary stream, including on cancellation."""
    with ZipFile(CancellableWriter(stream, check_cancelled), 'w', ZIP_DEFLATED,
                 allowZip64=True) as archive:
        ExcelWriter(workbook, archive).save()


def close_streaming_workbook(workbook):
    """Release worksheet streams and temporary XML on success or cancellation."""
    from pathlib import Path
    for sheet in workbook.worksheets:
        if workbook.write_only and not sheet.closed:
            try:
                sheet.close()
            except Exception:
                pass  # Cleanup must not replace the original export failure.
        writer = getattr(sheet, '_writer', None)
        if writer is not None and Path(writer.out).exists():
            writer.cleanup()
    workbook.close()
