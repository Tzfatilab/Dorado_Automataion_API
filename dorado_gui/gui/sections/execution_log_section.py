"""Execution-log rendering and progress display for the main window.

The host supplies the log widget and progress labels. Workflow execution stays
in AppWindow; this section only interprets and presents its messages.
"""
import json
import re
from datetime import datetime
from html import escape
from pathlib import Path
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QWidget
from core.recalculation_log import RecalculationLog


class ExecutionLogSection:
    """Keep message formatting, NanoTel summaries and progress state together."""

    def _open_execution_log_dialog(self):
        """Create or show the execution log dialog.

        Returns:
            None

        Inputs:
            None; uses instance state.
        """
        if self.log_dialog is None:
            self.log_dialog = QDialog(self)
            self.log_dialog.setWindowTitle("Execution Log")

            layout = QVBoxLayout()
            layout.setContentsMargins(8, 8, 8, 8)
            layout.setSpacing(6)
            layout.addWidget(self.log)

            progress_panel = QWidget()
            progress_panel.setObjectName("progressPanel")
            progress_layout = QVBoxLayout(progress_panel)
            progress_layout.setContentsMargins(8, 6, 8, 7)
            progress_layout.setSpacing(3)
            detail_row = QHBoxLayout()
            detail_row.setSpacing(5)
            detail_row.addWidget(self.progress_stage_label)
            detail_row.addWidget(self.progress_label, 1)
            detail_row.addWidget(self.progress_percent_label)
            progress_layout.addLayout(detail_row)
            progress_layout.addWidget(self.progress_bar)
            layout.addWidget(progress_panel)

            self.log_dialog.setLayout(layout)
            self.log_dialog.resize(700, 420)

        self.log_dialog.show()
        self.log_dialog.raise_()
        self.log_dialog.activateWindow()

    def _append_log_line(self, text):
        """Append a visible log line and remember that the last line is not blank.

        Args:
            text: Text to parse, display or write.

        Returns:
            None.
        """
        self.log.append(text)
        self._last_gui_log_blank = False

    def _append_log_blank(self):
        """Append one blank line, but never stack multiple blank lines.

        Inputs:
            None; uses instance state.

        Returns:
            None.
        """
        if getattr(self, "_last_gui_log_blank", False):
            return
        self.log.append("")
        self._last_gui_log_blank = True

    def _append_log(self, message):
        """Append a worker log message to the execution log widget.

        Args:
            message: Message to display or log.

        Returns:
            None.
        """
        if message is None:
            return

        message = message.replace("\r\n", "\n").rstrip("\n")
        if message == "":
            return

        for raw_line in message.split("\n"):
            line = self._normalize_log_prefix(raw_line)
            if line.strip() == 'Run started':
                self._recalculate_log = 'post_analysis' in getattr(self, 'selected_workflows', set())
                self._recalculation_formatter = RecalculationLog()
                self._barcode_progress_stage = None
                self._post_analysis_log = False
            if re.fullmatch(r'Step \d+/\d+: Post-analysis', line.strip()):
                self._post_analysis_log = True
                self._recalculation_formatter = RecalculationLog(reanalysis=getattr(self, '_recalculate_log', False))
            if line.strip().startswith(('Reanalyze:', 'Re-filter:', 'Recalculate:')):
                self._recalculate_log = True
            recalculate = getattr(self, '_recalculate_log', False)
            self._update_progress_from_log(line.strip())
            if re.fullmatch(r'Dashboard: barcode loading \d+/\d+ \([^)]+\)', line.strip()):
                continue  # Update the existing progress bar without adding log rows.
            if re.fullmatch(r'Stage progress: [\w-]+ \d+/\d+ \([^)]+\)', line.strip()):
                continue
            if recalculate or getattr(self, '_post_analysis_log', False):
                post_analysis_complete = bool(re.fullmatch(r'(?:OK\s+)?Post-analysis completed\.', line.strip()))
                if not hasattr(self, '_recalculation_formatter'):
                    self._recalculation_formatter = RecalculationLog()
                line = self._recalculation_formatter.format(line)
                if line is not None:
                    self._render_log_line(line)
                if post_analysis_complete:
                    self._post_analysis_log = False
                continue
            self._append_worker_log_line(line)

    @staticmethod
    def _normalize_log_prefix(line):
        """Remove nested tool timestamps; the GUI adds one consistent timestamp."""
        line = line.strip()
        severity = ''
        prefix = re.compile(
            r'^(?:(?:\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\]'
            r'|\[\d{2}:\d{2}:\d{2}\]|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)\s*(?:-\s*)?'
            r'|\[?(INFO|DEBUG|WARNING|WARN|ERROR|CRITICAL)\]?\s*(?:-\s*|:\s*|\s+))', re.I)
        while match := prefix.match(line):
            if match.group(1):
                level = match.group(1).upper()
                if level in {'ERROR', 'CRITICAL'}:
                    severity = 'ERROR'
                elif level in {'WARNING', 'WARN'} and severity != 'ERROR':
                    severity = 'WARNING'
                elif level == 'DEBUG' and not severity:
                    severity = 'DEBUG'
            line = line[match.end():].lstrip()
        progress = re.match(r'^Processing (?:NanoTel files|barcodes):\s*\d+/\d+\s*\([^)]*\)\s*(.*)$', line, re.I)
        if progress:
            return ExecutionLogSection._normalize_log_prefix(progress[1])
        summary = re.fullmatch(r'There (?:were|was) (\d+(?: or more)?) warnings?\s*\(use warnings\(\).*\)', line, re.I)
        if summary:
            count = summary[1]
            noun = 'warning' if count == '1' else 'warnings'
            return f'WARNING: R reported {count} {noun}. This summary does not include the warning details.'
        if severity and not line.upper().startswith(severity):
            line = severity + ': ' + line
        return line

    def _update_progress_from_log(self, line):
        """Keep the progress panel moving from the worker's streamed messages.

        Args:
            line: One line of source or process output.

        Returns:
            None.
        """
        if not line:
            return

        stage_progress = re.fullmatch(r'Stage progress: ([\w-]+) (\d+)/(\d+) \(([^)]+)\)', line)
        if stage_progress:
            stage, completed, total, active = stage_progress.groups()
            titles = {'telomere-filtering': 'Telomere filtering',
                      'mapping-filtering': 'Saved mapping filtering' if getattr(self, '_recalculate_log', False) else 'Mapping filtering',
                      'excel-tables': 'Excel barcode tables'}
            completed, total = int(completed), int(total)
            if stage in titles and total > 0:
                self._barcode_progress_stage = stage
                completed = min(completed, total)
                percent = completed * 100 // total
                self.progress_stage_label.setText(titles[stage])
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(percent)
                self.progress_percent_label.setText(f'{percent}%')
                detail = '' if active == 'complete' else ' - ' + active.removesuffix('_summary.csv').lower()
                self.progress_label.setText(f'{completed} of {total} barcodes processed{detail}')
            return

        barcode_loading = re.fullmatch(r'Dashboard: barcode loading (\d+)/(\d+) \(([^)]+)\)', line)
        if barcode_loading:
            completed, total = int(barcode_loading[1]), int(barcode_loading[2])
            if total > 0:
                completed = min(completed, total)
                percent = completed * 100 // total
                self.progress_stage_label.setText('Loading barcode data')
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(percent)
                self.progress_percent_label.setText(f'{percent}%')
                active = '' if barcode_loading[3] == 'complete' else f' - {barcode_loading[3]}'
                self.progress_label.setText(f'{completed} of {total} barcodes loaded{active}')
            return
        if line.startswith('Dashboard: saved data loaded'):
            self.progress_stage_label.setText('Dashboard charts')
            self._show_busy_progress('Building charts and HTML...')
            return
        if line.startswith(('Excel:', 'PDF:')):
            kind, detail = line.split(':', 1)
            self.progress_stage_label.setText(kind + ' export')
            self._show_busy_progress(detail.strip())
            return

        if getattr(self, '_recalculate_log', False):
            if line.startswith('STEP 1: NANOTEL ANALYSIS'):
                self.progress_stage_label.setText('Telomere filtering')
                self._show_busy_progress('Refiltering saved telomeric reads...')
                return
            if line.startswith('STEP 2: MAPPING ANALYSIS'):
                self.progress_stage_label.setText('Saved mapping filtering')
                self._show_busy_progress('Refiltering saved alignments...')
                return
            match = re.match(r'Processing NanoTel file:\s*(barcode\d+)_summary\.csv', line, re.I)
            if match:
                if getattr(self, '_barcode_progress_stage', None) != 'telomere-filtering':
                    self._show_busy_progress('Refiltering ' + match[1].lower())
                return
            if line.startswith('Generating All Barcodes dashboard and Excel workbook'):
                self.progress_stage_label.setText('Dashboard and Excel')
                self._show_busy_progress('Generating reports...')
                return

        barcode_match = re.match(r"Processing\s+(barcode\d+)", line, re.IGNORECASE)
        if barcode_match:
            self._nanotel_current_barcode = barcode_match.group(1)
            self.progress_stage_label.setText("NanoTel analysis ·")
            self._show_busy_progress(f"Processing {self._nanotel_current_barcode} · starting...")
            return

        # Accept both NanoTel's current output and a total-aware form, so the GUI
        # becomes determinate automatically if the backend reports "of N".
        chunk_match = re.search(
            r"(?:processing\s+chunk|NanoTel:\s*chunk)\s+(\d+)"
            r"(?:\s+of\s+(\d+))?",
            line,
            re.IGNORECASE,
        )
        if chunk_match:
            chunk = int(chunk_match.group(1))
            total = int(chunk_match.group(2)) if chunk_match.group(2) else None
            barcode = getattr(self, "_nanotel_current_barcode", "sample")
            if total and total > 0:
                percent = min(100, round(chunk * 100 / total))
                self.progress_bar.setRange(0, 100)
                if chunk >= total:
                    # Reading the final chunk does not mean NanoTel has finished:
                    # it still combines results, calculates statistics, and writes files.
                    # Reserve 100% for the worker's real completion signal.
                    self.progress_bar.setValue(95)
                    self.progress_label.setText(f"Processing {barcode}")
                    self.progress_percent_label.setText("")
                else:
                    self.progress_bar.setValue(percent)
                    self.progress_label.setText(f"Processing {barcode}")
                    self.progress_percent_label.setText(f"{percent}%")
            else:
                self._show_busy_progress(f"Processing {barcode}")
            return

        if line.strip().startswith("NanoTel completed for "):
            self._show_busy_progress("NanoTel complete · continuing workflow...")
            return

        stage = line.strip()
        if stage in {
            "Basecalling", "Demultiplexing", "BAM to FASTQ conversion",
            "NanoTel analysis", "Alignment", "Post-analysis",
        }:
            self.progress_stage_label.setText(f"{stage} ·")
            self._show_busy_progress("Running...")

    def _show_busy_progress(self, text):
        """Show Qt's animated indeterminate bar for work with no known total.

        Args:
            text: Text to parse, display or write.

        Returns:
            None.
        """
        self.progress_label.setText(text)
        self.progress_percent_label.setText("")
        self.progress_bar.setRange(0, 0)

    def _append_worker_log_line(self, line):
        """Normalize, filter, and render one worker log line.

        Args:
            line: One line of source or process output.

        Returns:
            None.
        """
        line = self._prepare_log_line(line)
        if line is None:
            return

        analysis_line = line.strip()
        if re.match(r"^NanoTel:\s*chunk\s+\d+", analysis_line, re.IGNORECASE):
            return
        if self._handle_nanotel_analysis_result(analysis_line):
            return
        if self._handle_nanotel_result_path(analysis_line):
            return
        if self._consume_next_nanotel_result_path():
            return
        if self._handle_nanotel_state_line(analysis_line):
            return
        if self._handle_nanotel_stats_line(analysis_line):
            return
        if self._should_skip_log_detail(analysis_line):
            return
        if self._handle_hidden_log_section(analysis_line):
            return

        self._render_log_line(line)

    def _prepare_log_line(self, line):
        """Clean status glyphs and rewrite verbose NanoTel phrases.

        Args:
            line: One line of source or process output.

        Returns:
            Display-ready log text, or None when the line should be hidden.
        """
        line = line.translate(str.maketrans("", "", "\u2705\u274c\u2713\u2717\u25b6\u2715\u2022\u21b3"))
        for bad_status in ("ג“", "ג—"):
            line = line.replace(bad_status, "")
        line = re.sub(r"^(\s*)(OK|ERROR)\s+", r"\1", line)
        line = re.sub(r"^\s+(?=All .+ prerequisites validated$)", "", line)
        analysis_line = line.strip()

        chunk_match = re.match(r"processing chunk\s+(\d+)", analysis_line, re.IGNORECASE)
        if chunk_match:
            chunk_index = int(chunk_match.group(1))
            return f"NanoTel: chunk {chunk_index} complete"

        if (
            "The input argumetns for this run" in analysis_line
            or "The input arguments for this run" in analysis_line
        ):
            self._nanotel_actual_tvr_enabled = False
            return line.replace(analysis_line, "NanoTel settings")
        if analysis_line and set(analysis_line) <= {"#"}:
            return None
        if analysis_line.startswith("The patterns to search:"):
            return line.replace("The patterns to search:", "Telomere pattern:", 1)
        if analysis_line.startswith("The sub-sequence length"):
            value = analysis_line.split(":", 1)[1].strip() if ":" in analysis_line else ""
            return f"Sub-sequence length: {value}"
        if analysis_line.startswith("The minimal density for a telomeric subseq:"):
            return line.replace(
                "The minimal density for a telomeric subseq:",
                "Minimum telomere density:",
                1,
            )
        if analysis_line.startswith("Additional Telomere variant repeats patterns were added:"):
            self._nanotel_actual_tvr_enabled = True
        return line

    def _nanotel_km_log_enabled(self):
        """True when the recorded organism permits KM log details.

        Inputs:
            None; uses instance state.

        Returns:
            True when the recorded organism permits KM log details.
        """
        organism = getattr(self, "_nanotel_log_organism", None)
        if organism is None:
            selector = getattr(self, "organism", None)
            organism = selector.currentText() if selector is not None else ""
        name = str(organism).strip().casefold()
        return bool(name) and name not in {"human", "homo sapiens"}

    def _handle_nanotel_analysis_result(self, analysis_line):
        """Present assessed KM output; do not refit or reapply reporting policy.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        prefix = "NanoTel analysis JSON saved to:"
        if not analysis_line.startswith(prefix):
            return False
        self._flush_pending_nanotel_stats_table()
        if not self._nanotel_km_log_enabled():
            return True
        try:
            path = Path(analysis_line[len(prefix):].strip())
            result = json.loads(path.read_text(encoding="utf-8"))
            barcode = result["barcode"]
            median = result["km_median_telomeric_length_bp"]
            lower = result["km_median_95_ci_lower_bp"]
            upper = result["km_median_95_ci_upper_bp"]
            width = result["km_whole_relative_ci_width_pct"]
            reason = result["km_reporting_reason"]
            # Check completeness of approved output, not a second statistical rule.
            # KM-input censoring remains in CSV only; do not add it to this table.
            reported = all(value is not None for value in (median, lower, upper))
            values = (
                str(barcode),
                f"{median:,.0f} bp" if reported else "Not reported",
                f"{lower:,.0f}-{upper:,.0f} bp" if reported else "Not reported",
                f"{width:.1f}%" if width is not None else "Not available",
                "Reported" if reported else "Not reported",
            )
            headers = ("Barcode", "KM median", "95% CI", "Whole CI width", "Reporting")
            style = "padding: 3px 7px; border: 1px solid #d7dce1;"
            header = "".join(f'<th style="{style}">{escape(label)}</th>' for label in headers)
            cells = "".join(f'<td style="{style}">{escape(value)}</td>' for value in values)
        except (OSError, ValueError, KeyError, TypeError):
            self._append_timestamped_text("    NanoTel KM report could not be read.")
            return True

        self._append_timestamped_text("    NanoTel KM reporting")
        self._append_log_line(
            f'<table style="border-collapse: collapse;"><tr>{header}</tr><tr>{cells}</tr></table>'
        )
        if reason:
            self._append_log_line(f"<p>{escape(str(reason))}</p>")
        self._append_log_blank()
        return True

    def _handle_nanotel_result_path(self, analysis_line):
        """Collapse NanoTel output file paths into one result-directory line.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        if not (
            analysis_line.startswith("NanoTel summary CSV saved to:")
            or analysis_line.startswith("NanoTel read IDs saved to:")
        ):
            return False

        self._flush_pending_nanotel_stats_table()
        result_path = analysis_line.split(":", 1)[1].strip()
        if not result_path:
            self._hide_next_nanotel_result_path = True
            return True

        result_dir = str(Path(result_path).parent)
        shown_dirs = getattr(self, "_shown_nanotel_result_dirs", set())
        if result_dir not in shown_dirs:
            shown_dirs.add(result_dir)
            self._shown_nanotel_result_dirs = shown_dirs
            self._append_timestamped_text(
                f"    Barcode results saved under: {result_dir}"
            )
        return True

    def _consume_next_nanotel_result_path(self):
        """Hide wrapped NanoTel result paths emitted on the following line.

        Inputs:
            None; uses instance state.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        if getattr(self, "_hide_next_nanotel_result_path", False):
            self._hide_next_nanotel_result_path = False
            return True
        return False

    def _handle_nanotel_state_line(self, analysis_line):
        """Track NanoTel state while suppressing raw helper lines.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        if analysis_line == "The input files:":
            self._hide_next_nanotel_input_path = True
            return True
        if analysis_line == "NanoTel analysis":
            self._nanotel_seen_barcode_processing = False
            return False
        if getattr(self, "_hide_next_nanotel_input_path", False):
            self._hide_next_nanotel_input_path = False
            return True
        if analysis_line.startswith("Resolved barcode file prefix:"):
            self._nanotel_current_barcode = analysis_line.split(":", 1)[1].strip()
            return False
        if re.match(r"^Processing barcode\d+", analysis_line):
            if getattr(self, "_nanotel_seen_barcode_processing", False):
                self._append_log_blank()
            self._nanotel_seen_barcode_processing = True
        return False

    def _handle_nanotel_stats_line(self, analysis_line):
        """Collect NanoTel stat-table lines and render one compact table.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        tvr_title = "Telomere length with 1 mismatch allowed + tvr patterns.:"

        if analysis_line == "Summary statistics of the sample reads length:":
            self._flush_pending_nanotel_stats_table()
            self._nanotel_stat_title = "Sample read length"
            self._nanotel_stat_tables = {}
            self._nanotel_pending_stats_render = False
            return True
        if analysis_line == "Summary statistics for the Telomeric reads:":
            return True

        stat_titles = {
            "reads length:": "Telomeric read length",
            "Telomere length:": "Telomere length",
            "Telomere length with 1 mismatch allowed:": "Telomere length (1 mismatch)",
            tvr_title: "Telomere length (1 mismatch + TVR)",
        }
        if analysis_line in stat_titles:
            self._nanotel_stat_title = stat_titles[analysis_line]
            return True
        if getattr(self, "_nanotel_stat_title", None) and analysis_line.startswith("Min."):
            self._nanotel_stat_values_pending = True
            return True
        if getattr(self, "_nanotel_stat_values_pending", False):
            self._nanotel_stat_values_pending = False
            self._store_nanotel_stat_values(analysis_line.split())
            return True
        return False

    def _store_nanotel_stat_values(self, values):
        """Store one NanoTel stats row and render when the table is complete.

        Args:
            values: Values to display, aggregate or store.

        Returns:
            None.
        """
        if len(values) != 6:
            return
        tables = getattr(self, "_nanotel_stat_tables", {})
        tables[self._nanotel_stat_title] = values
        self._nanotel_stat_tables = tables
        if self._nanotel_stat_title == "Telomere length (1 mismatch + TVR)":
            self._flush_pending_nanotel_stats_table()
        elif self._nanotel_stat_title == "Telomere length (1 mismatch)":
            if self._nanotel_tvr_is_enabled():
                self._nanotel_pending_stats_render = True
            else:
                self._flush_pending_nanotel_stats_table()
        self._nanotel_stat_title = None

    def _nanotel_tvr_is_enabled(self):
        """Return True when this NanoTel process confirmed TVR patterns.

        Inputs:
            None; uses instance state.

        Returns:
            Boolean result.
        """
        return bool(getattr(self, "_nanotel_actual_tvr_enabled", False))

    def _flush_pending_nanotel_stats_table(self):
        """Render any collected NanoTel statistics once, then clear the buffer.

        Inputs:
            None; uses instance state.

        Returns:
            None.
        """
        tables = getattr(self, "_nanotel_stat_tables", {})
        if not tables:
            self._nanotel_pending_stats_render = False
            return
        self._append_nanotel_stats_table(tables)
        self._nanotel_stat_tables = {}
        self._nanotel_pending_stats_render = False

    def _should_skip_log_detail(self, analysis_line):
        """Skip duplicate or low-value details from verbose tools.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the diagnostic line should be hidden in the GUI.
        """
        if analysis_line.startswith("NanoTel completed for "):
            self._flush_pending_nanotel_stats_table()
        return (
            (
                analysis_line.startswith("NanoTel completed for ")
                and " in " not in analysis_line
            )
            or analysis_line.endswith("R analysis completed")
            or analysis_line.startswith("Post-analysis failed: Post-analysis failed:")
            or analysis_line.startswith("Command completed in ")
            or analysis_line.startswith("Work started at:")
        )

    def _handle_hidden_log_section(self, analysis_line):
        """Hide workflow summaries and long R environment blocks.

        Args:
            analysis_line: NanoTel or R process-output line being interpreted.

        Returns:
            True when the operation or check succeeds; False when it does not.
        """
        if analysis_line in {"WORKFLOW COMPLETED SUCCESSFULLY", "=== WORKFLOW SUMMARY ==="}:
            self._hide_workflow_summary = True
            return True
        if getattr(self, "_hide_workflow_summary", False):
            if (
                "PIPELINE COMPLETED SUCCESSFULLY" in analysis_line
                or "PIPELINE FAILED" in analysis_line
                or analysis_line == "Pipeline finished successfully"
            ):
                self._hide_workflow_summary = False
                return False
            return True
        if analysis_line.startswith("Log Path:"):
            self._hide_r_environment_details = True
            return True
        if getattr(self, "_hide_r_environment_details", False):
            if analysis_line.startswith("Log Start Time:"):
                self._hide_r_environment_details = False
            return True
        return False

    def _append_timestamped_text(self, text):
        """Append escaped text with the standard GUI timestamp prefix.

        Args:
            text: Text to parse, display or write.

        Returns:
            None.
        """
        timestamp_text = datetime.now().strftime("%H:%M:%S")
        self._append_log_line(
            f'<span style="color: #777;">[{timestamp_text}]</span> '
            f'<span style="white-space: pre-wrap;">{escape(text)}</span>'
        )

    def _render_log_line(self, line):
        """Render one normalized log line with timestamp and emphasis.

        Args:
            line: One line of source or process output.

        Returns:
            None.
        """
        if not line:
            self._append_log_blank()
            return

        if re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} - ', line):
            self._append_log_line(line)
            return

        timestamp_text = datetime.now().strftime("%H:%M:%S")
        is_stage_title = self._is_stage_title(line)
        is_key_update = self._is_key_update(line, is_stage_title)
        is_section_title = self._is_section_title(line, is_stage_title)
        is_major_milestone = self._is_major_milestone(line)
        status = '' if re.match(r'^\s*(?:ERROR|WARNING|CRITICAL|OK)\b', line, re.I) else self._line_status_prefix(line)

        leading = re.match(r"^\s*", line).group(0)
        body = line[len(leading):]
        text = escape(f"{leading}{status}{body}")
        if is_key_update:
            text = f"<b>{text}</b>"

        timestamp = f'<span style="color: #777;">[{timestamp_text}]</span> '
        if is_major_milestone:
            self._append_log_line('<span style="color: #999;">============================================================</span>')
        elif is_section_title and line not in {"Run started", "Setting up workflow"}:
            self._append_log_blank()

        self._append_log_line(f'{timestamp}<span style="white-space: pre-wrap;">{text}</span>')

        if is_major_milestone:
            self._append_log_line('<span style="color: #999;">============================================================</span>')
        elif is_section_title:
            self._append_log_line(f'{timestamp}<span style="color: #999;">========================</span>')

    @staticmethod
    def _is_stage_title(line):
        """True when the line matches a known workflow stage heading.

        Args:
            line: One line of source or process output.

        Returns:
            True when the line matches a known workflow stage heading.
        """
        return line in {
            "Basecalling",
            "Demultiplexing",
            "BAM to FASTQ conversion",
            "NanoTel analysis",
            "Alignment",
            "Post-analysis",
            "Telomere filtering",
            "Saved mapping filtering",
            "Generating dashboard and Excel workbook...",
        }

    @staticmethod
    def _is_key_update(line, is_stage_title):
        """True when the line is a user-facing progress update.

        Args:
            line: One line of source or process output.
            is_stage_title: Whether the log line identifies a workflow stage.

        Returns:
            True when the line is a user-facing progress update.
        """
        lower_line = line.lower()
        return (
            line == "Run started"
            or line.endswith(" workflow")
            or line == "Run details"
            or line.startswith("Step ")
            or is_stage_title
            or line.startswith("Command failed")
            or line.startswith("Basecalling:")
            or line.endswith(" completed.")
            or "pipeline completed" in lower_line
            or " failed" in lower_line
        )

    @staticmethod
    def _is_section_title(line, is_stage_title):
        """True when the line starts a new log section.

        Args:
            line: One line of source or process output.
            is_stage_title: Whether the log line identifies a workflow stage.

        Returns:
            True when the line starts a new log section.
        """
        return (
            line == "Run started"
            or line.endswith(" workflow")
            or line == "Run details"
            or line.startswith("Step ")
            or is_stage_title
        )

    @staticmethod
    def _is_major_milestone(line):
        """True when the line marks a workflow start, completion or failure.

        Args:
            line: One line of source or process output.

        Returns:
            True when the line marks a workflow start, completion or failure.
        """
        lower_line = line.lower()
        return (
            line == "Run started"
            or line == "Pipeline finished successfully"
            or "pipeline completed" in lower_line
            or "pipeline failed" in lower_line
        )

    @staticmethod
    def _line_status_prefix(line):
        """Status prefix for the displayed line, or an empty string.

        Args:
            line: One line of source or process output.

        Returns:
            Status prefix for the displayed line, or an empty string.
        """
        if line == "Pipeline finished successfully":
            return ""

        lower_line = line.lower()
        # Ignore zero-failure counts in raw and compact stage summaries.
        lower_line = re.sub(r'\bfailed:\s*0\b|\b0\s+failed\b(?!\s*:)', '', lower_line)
        is_failure = (
            " failed" in lower_line
            or "could not be completed" in lower_line
            or line.startswith("Required tool not found:")
            or line.startswith("Missing tools:")
            or " requires samtools or" in lower_line
        )
        is_success = (
            " completed" in lower_line
            or " completed successfully" in lower_line
        ) and not is_failure
        return "ERROR " if is_failure else "OK " if is_success else ""

    def _append_nanotel_stats_table(self, tables):
        """Render NanoTel read and telomere distributions in one compact table.

        Args:
            tables: Parsed summary tables to display.

        Returns:
            None.
        """
        timestamp = datetime.now().strftime("%H:%M:%S")
        content_indent = self.log.fontMetrics().horizontalAdvance(f"[{timestamp}]     ")
        headers = ("Min.", "1st Qu.", "Median", "Mean", "3rd Qu.", "Max.")
        table_order = (
            "Sample read length",
            "Telomeric read length",
            "Telomere length",
            "Telomere length (1 mismatch)",
            "Telomere length (1 mismatch + TVR)",
        )
        allow_mismatch = bool(
            getattr(self, "_nanotel_allow_mismatch", False)
        )
        header_html = "".join(
            f'<th style="padding: 3px 7px; text-align: right; color: #555; '
            f'background: #f1f3f5; border: 1px solid #d7dce1;">{header}</th>'
            for header in headers
        )
        rows_html = ""
        for title in table_order:
            # When "Allow 1 mismatch" is off, do not show mismatch results.
            # Show the TVR result with an exact-match label instead.
            if not allow_mismatch and title == "Telomere length (1 mismatch)":
                continue
            values = tables.get(title)
            if not values:
                continue
            display_title = title
            if (
                not allow_mismatch
                and title == "Telomere length (1 mismatch + TVR)"
            ):
                display_title = "Telomere length (+ TVR)"
            value_html = "".join(
                f'<td style="padding: 3px 7px; text-align: right; '
                f'border: 1px solid #d7dce1;">{escape(value)}</td>'
                for value in values
            )
            rows_html += (
                '<tr>'
                f'<td style="padding: 3px 7px; border: 1px solid #d7dce1; '
                f'font-weight: 600;">{escape(display_title)}</td>{value_html}</tr>'
            )
        barcode = getattr(self, "_nanotel_current_barcode", "")
        title = "NanoTel analysis summary statistics"
        if barcode:
            title = f"NanoTel analysis summary statistics for {barcode}"
        self._append_log_line(
            f'<span style="color: #777;">[{timestamp}]</span> '
            f'<span style="white-space: pre-wrap;">    {escape(title)}</span>'
        )
        self._append_log_blank()
        self._append_log_line(
            f'<table style="border-collapse: collapse; margin: 2px 0 5px {content_indent}px;">'
            '<tr><th style="padding: 3px 7px; text-align: left; color: #555; '
            'background: #f1f3f5; border: 1px solid #d7dce1;">Statistic</th>'
            f'{header_html}</tr>{rows_html}</table>'
        )
        self._append_log_blank()

