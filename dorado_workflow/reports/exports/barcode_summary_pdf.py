"""Publish the Excel barcode-summary rows as a compact, paginated PDF."""
from html import escape
import math
import os
from pathlib import Path
import tempfile


def validate_pdf_dependencies():
    """Check PDF support before importing large report sources."""
    from importlib import import_module
    try:
        import_module('reportlab.platypus')
    except ImportError as exc:
        raise RuntimeError(
            'Barcode-summary PDF requires reportlab. In the Python environment '
            'running Telomere Analyzer, run: python -m pip install "reportlab>=4,<5"'
        ) from exc


def write_barcode_summary_pdf(label, summary, destination, check_cancelled=None):
    """Reuse displayed Excel measurements; never reimport detailed read tracks."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4, A3, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
    from openpyxl.utils.cell import range_boundaries

    check_cancelled = check_cancelled or (lambda: None)
    check_cancelled()
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    headers = summary['headers']
    count = len(headers)
    page_size = landscape(A4 if count <= 12 else A3)
    margin = 24
    available = page_size[0] - 2 * margin
    first_width = 70
    widths = [first_width] + [(available - first_width) / (count - 1)] * (count - 1)
    body = ParagraphStyle('summary-value', fontName='Helvetica', fontSize=8,
                          leading=10, alignment=TA_CENTER, splitLongWords=False)
    heading = ParagraphStyle('summary-heading', parent=body, fontName='Helvetica-Bold',
                             textColor=colors.white, fontSize=7.5, leading=9)

    def paragraph(value, style):
        return Paragraph(escape(str(value if value is not None else '')), style)

    rows = [[paragraph(value, heading) for value in headers],
            [paragraph(value, heading) for value in summary['subheaders']]]
    for record in summary['rows']:
        check_cancelled()
        formatted = []
        for column, value in enumerate(record, 1):
            number_format = summary['formats'].get(column, '')
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                value = (f'{value * 100:.2f}%' if number_format.endswith('%') else
                         f'{value:,.3f}' if number_format == '0.000' else
                         f'{int(value):,}' if value == int(value) else f'{value:g}')
            formatted.append(paragraph(value, body))
        rows.append(formatted)
    style = [('BACKGROUND', (0, 0), (-1, 1), colors.HexColor('#18324D')),
             ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
             ('LEFTPADDING', (0, 0), (-1, -1), 4),
             ('RIGHTPADDING', (0, 0), (-1, -1), 4),
             ('TOPPADDING', (0, 0), (-1, -1), 6),
             ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
             ('GRID', (0, 0), (-1, 1), .3, colors.HexColor('#C6D4E4')),
             ('LINEBELOW', (0, 2), (-1, -1), .3, colors.HexColor('#DCE5EF')),
             ('ROWBACKGROUNDS', (0, 2), (-1, -1), [colors.white, colors.HexColor('#F3F6FA')])]
    for merged in summary['merges']:
        left, top, right, bottom = range_boundaries(merged)
        style.append(('SPAN', (left - 1, top - 1), (right - 1, bottom - 1)))
    table = LongTable(rows, colWidths=widths, repeatRows=2, hAlign='LEFT',
                      style=TableStyle(style))

    def footer(canvas, document):
        check_cancelled()
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#53627F'))
        canvas.drawRightString(page_size[0] - margin, 12, f'Page {document.page}')
        canvas.restoreState()

    title = ParagraphStyle('summary-title', fontName='Helvetica-Bold', fontSize=15, leading=19)
    subtitle = ParagraphStyle('summary-run', fontName='Helvetica', fontSize=9, leading=12,
                              textColor=colors.HexColor('#53627F'))
    descriptor, temporary = tempfile.mkstemp(prefix='barcode-summary-', suffix='.tmp.pdf', dir=destination.parent)
    os.close(descriptor)
    try:
        document = SimpleDocTemplate(temporary, pagesize=page_size, rightMargin=margin,
                                     leftMargin=margin, topMargin=margin, bottomMargin=margin,
                                     title='Barcode summary', author='Telomere Analyzer')
        document.build([paragraph('Barcode summary', title), Spacer(1, 5),
                        paragraph(label, subtitle), Spacer(1, 12), table],
                       onFirstPage=footer, onLaterPages=footer)
        check_cancelled()
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return destination
