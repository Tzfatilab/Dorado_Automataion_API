#!/usr/bin/env python3
"""
Dorado Workflow - Main Entry Point
==================================

Command-line interface for the Dorado workflow system.

Usage:
    # POD5 workflow (complete pipeline)
    python -m dorado_workflow.main pod5 Trial_75 /path/to/pod5 --organism mouse

    # FASTQ workflow (from MinKNOW output)
    python -m dorado_workflow.main fastq Trial_75 /path/to/fastq --organism mouse

    # Single process execution
    python -m dorado_workflow.main nanotel Trial_75 /path/to/fastq
    python -m dorado_workflow.main align Trial_75 /path/to/fastq --organism mouse
    python -m dorado_workflow.main r-analysis Trial_75 --filtration --mapping --methylation

    # Show version
    python -m dorado_workflow.main --version
"""

import sys
import argparse
from pathlib import Path
from typing import Optional, Callable

# Preserve direct source execution while also supporting installed package entry points.
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dorado_workflow.managers.barcode_manager import BarcodeManager
from dorado_workflow.managers.config_manager import ConfigManager
from dorado_workflow.managers.path_manager import PathManager
from dorado_workflow.operators.workflow_operator import WorkflowOperator
from dorado_workflow.processors.base import WorkflowContext
from dorado_workflow.utils.command_executor import CommandExecutor
from dorado_workflow.utils.logger import WorkflowLogger
from dorado_workflow.utils.cancellation import WorkflowCancelled


def setup_context(
        trial_name: str,
        base_output_dir: Optional[str] = None,
        config_path: Optional[str] = None,
        organism: Optional[str] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        log_level: str = "INFO",
        config_data: Optional[dict] = None,
) -> WorkflowContext:
    """Initialize and setup workflow context with all dependencies.

    Args:
        trial_name: Name of the trial (e.g., "Trial_75")
        base_output_dir: Base output directory (optional)
        config_path: Path to config file (optional, uses default if not provided)
        organism: Optional[str]; organism label selecting reference and analysis defaults. Default: None.
        log_callback: Optional[Callable[[str], None]]; callback receiving workflow log messages. Default: None.
        log_level: str; minimum severity included in logging. Default: 'INFO'.
        config_data: Optional[dict]; configuration snapshot supplied for this run. Default: None.

    Returns:
        WorkflowContext with all initialized dependencies
    """
    # Initialize configuration
    if config_data is not None:
        config = ConfigManager(config_data=config_data)
    elif config_path:
        config = ConfigManager(config_path)
    else:
        config = ConfigManager()

    if organism:
        config.set_organism(organism)

    # Initialize path manager
    path_mgr = PathManager(trial_name, base_output_dir, config_manager=config)

    # Initialize logger
    log_file = path_mgr.get_log_file_path()
    logger = WorkflowLogger(
        log_file,
        log_level=config.get_logging_config().get("log_level", log_level) if config_data is not None else log_level,
        log_callback=log_callback,
    )

    logger.info(f"Dorado Workflow v2.0 - Trial: {trial_name}", gui_visible=False)

    # Initialize command executor
    executor = CommandExecutor(logger)

    # Initialize barcode manager
    barcode_mgr = BarcodeManager()

    # Create and return context
    context = WorkflowContext(logger, config, path_mgr, barcode_mgr, executor)

    return context


def _cli_context(args):
    """Use saved organism defaults unless explicitly overridden on the CLI."""
    context = setup_context(args.trial_name, args.output_dir, args.config,
                            organism=getattr(args, 'organism', None))
    overrides = {name: getattr(args, name) for name in ('summary_only', 'include_km')
                 if getattr(args, name, None) is not None}
    if overrides:
        context.config_manager.update_nanotel_params(overrides)
    return context


def cmd_pod5_workflow(args) -> int:
    """Execute POD5 complete workflow.

    Args:
        args: Command-line arguments or forwarded positional arguments.

    Returns:
        Exit status: zero for success and nonzero for failure.
    """
    context = _cli_context(args)
    if getattr(args, 'methylation', False) and not context.config_manager.get_basecalling_params().get('modified_bases'):
        raise ValueError('--methylation requires basecalling.modified_bases in the config.')
    operator = WorkflowOperator(context)

    success = operator.run_pod5_workflow(
        pod5_input=args.input,
        organism=context.config_manager.get_current_organism(),
        run_mapping=getattr(args, 'mapping', False),
        methylation_enabled=getattr(args, 'methylation', False),
        align_during_basecalling=getattr(args, 'align_during_basecalling', False),
    )

    return 0 if success else 1


def cmd_fastq_workflow(args) -> int:
    """Execute FASTQ workflow.

    Args:
        args: Command-line arguments or forwarded positional arguments.

    Returns:
        Exit status: zero for success and nonzero for failure.
    """
    if getattr(args, 'has_methylation', False) and not getattr(args, 'mapping', True):
        raise ValueError('--has-methylation requires mapping; remove --no-mapping.')
    if getattr(args, 'has_methylation', False) and not getattr(args, 'bam_is_aligned', False):
        raise ValueError('--has-methylation requires --bam-is-aligned and BAM input with saved reference alignments.')
    if getattr(args, 'bam_is_aligned', False) and not getattr(args, 'has_methylation', False):
        raise ValueError('--bam-is-aligned is used with --has-methylation; ordinary mapping uses fresh subtelomeric queries.')
    if getattr(args, 'has_methylation', False):
        source = Path(args.input)
        has_bam = source.suffix.lower() == '.bam' if source.is_file() else any(source.rglob('*.bam'))
        if not has_bam:
            raise ValueError('--has-methylation requires BAM input with modified-base tags; FASTQ has no methylation tags.')
    context = _cli_context(args)
    operator = WorkflowOperator(context)

    success = operator.run_nanotel_workflow(
        path_input=args.input,
        organism=context.config_manager.get_current_organism(),
        run_mapping=getattr(args, 'mapping', True),
        has_methylation=getattr(args, 'has_methylation', False),
        bam_is_aligned=getattr(args, 'bam_is_aligned', False),
    )

    return 0 if success else 1


def cmd_nanotel_only(args) -> int:
    """Execute NanoTel analysis only.

    Args:
        args: Command-line arguments or forwarded positional arguments.

    Returns:
        Exit status: zero for success and nonzero for failure.
    """
    context = _cli_context(args)
    operator = WorkflowOperator(context)

    success = operator.run_nanotel_only(fastq_input=args.input)

    return 0 if success else 1


def cmd_alignment_only(args) -> int:
    """Execute alignment only.

    Args:
        args: Command-line arguments or forwarded positional arguments.

    Returns:
        Exit status: zero for success and nonzero for failure.
    """
    context = _cli_context(args)
    operator = WorkflowOperator(context)

    success = operator.run_alignment_only(
        fastq_input=args.input,
        organism=context.config_manager.get_current_organism()
    )

    return 0 if success else 1


def cmd_r_analysis_only(args) -> int:
    """Execute R analysis only.

    Args:
        args: Command-line arguments or forwarded positional arguments.

    Returns:
        Exit status: zero for success and nonzero for failure.
    """
    if not any((args.filtration, args.mapping, args.methylation)):
        raise ValueError('Select at least one post-analysis stage.')
    context = _cli_context(args)
    operator = WorkflowOperator(context)

    success = operator.run_r_analysis_only(
        run_filtration=args.filtration,
        run_mapping=args.mapping,
        run_methylation=args.methylation
    )

    return 0 if success else 1


def main():
    """Main entry point with argument parsing.

    Inputs:
        None.

    Returns:
        None.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dorado_workflow.main',
        description="Dorado Workflow - Nanopore sequencing data processing pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Complete POD5 workflow
  python -m dorado_workflow.main pod5 Trial_75 /data/pod5_files --organism mouse

  # FASTQ workflow (from MinKNOW)
  python -m dorado_workflow.main fastq Trial_75 /data/fastq_pass --organism human

  # Single processes
  python -m dorado_workflow.main nanotel Trial_75 /data/fastqs
  python -m dorado_workflow.main align Trial_75 /data/fastqs --organism mouse

  # R analysis - all three by default
  python -m dorado_workflow.main r-analysis Trial_75

  # R analysis - selective (use --no-* flags to skip)
  python -m dorado_workflow.main r-analysis Trial_75 --no-mapping --no-methylation  # filtration only
  python -m dorado_workflow.main r-analysis Trial_75 --no-filtration                 # mapping & methylation only
        """
    )

    parser.add_argument('--version', action='version', version='Dorado Workflow v2.0')
    parser.add_argument('--config', type=str, help='Path to custom config file')
    parser.add_argument('--output-dir', type=str, help='Base output directory')

    subparsers = parser.add_subparsers(dest='command', help='Workflow command')
    subparsers.required = True

    # POD5 workflow
    parser_pod5 = subparsers.add_parser(
        'pod5',
        help='Run complete POD5 workflow (basecall -> demux -> nanotel -> align -> R analysis)'
    )
    parser_pod5.add_argument('trial_name', help='Trial name (e.g., Trial_75)')
    parser_pod5.add_argument('input', help='Path to POD5 input (file or directory)')
    parser_pod5.add_argument('--organism', default=None,
                             help='Reference key from config (e.g. human or reference_custom); default: saved organism')
    parser_pod5.add_argument('--mapping', action=argparse.BooleanOptionalAction, default=False,
                             help='Map subtelomeric queries (default: off)')
    parser_pod5.add_argument('--methylation', action='store_true',
                             help='Analyze modified bases; requires configured modified-base calling and mapping tools')
    parser_pod5.add_argument('--align-during-basecalling', action='store_true',
                             help='Align during basecalling; also enables downstream mapping')
    parser_pod5.set_defaults(func=cmd_pod5_workflow)

    # FASTQ workflow
    parser_fastq = subparsers.add_parser(
        'fastq',
        help='Run FASTQ workflow (nanotel -> align -> R filtration)'
    )
    parser_fastq.add_argument('trial_name', help='Trial name (e.g., Trial_75)')
    parser_fastq.add_argument('input', help='Path to FASTQ or BAM input')
    parser_fastq.add_argument('--organism', default=None,
                              help='Reference key from config (e.g. human or reference_custom); default: saved organism')
    parser_fastq.add_argument('--mapping', action=argparse.BooleanOptionalAction, default=True,
                              help='Run chromosome mapping (default: on; --no-mapping skips it)')
    parser_fastq.add_argument('--has-methylation', action='store_true',
                              help='Aligned BAM input contains modified-base tags; requires --bam-is-aligned')
    parser_fastq.add_argument('--bam-is-aligned', action='store_true',
                              help='BAM input already has reference alignments (used with --has-methylation)')
    parser_fastq.set_defaults(func=cmd_fastq_workflow)

    # NanoTel only
    parser_nanotel = subparsers.add_parser(
        'nanotel',
        help='Run NanoTel analysis only'
    )
    parser_nanotel.add_argument('trial_name', help='Trial name')
    parser_nanotel.add_argument('input', help='Path to FASTQ directory')
    parser_nanotel.set_defaults(func=cmd_nanotel_only)

    # Alignment only
    parser_align = subparsers.add_parser(
        'align',
        help='Run alignment only'
    )
    parser_align.add_argument('trial_name', help='Trial name')
    parser_align.add_argument('input', help='Path to FASTQ directory')
    parser_align.add_argument('--organism', default=None,
                              help='Reference key from config (e.g. human or reference_custom); default: saved organism')
    parser_align.set_defaults(func=cmd_alignment_only)

    # R analysis only
    parser_r = subparsers.add_parser(
        'r-analysis',
        help='Run R analysis only (requires prior NanoTel and/or alignment outputs)'
    )
    parser_r.add_argument('trial_name', help='Trial name')
    parser_r.add_argument('--no-filtration', dest='filtration', action='store_false', default=True,
                          help='Skip NanoTel filtration (default: run filtration)')
    parser_r.add_argument('--no-mapping', dest='mapping', action='store_false', default=True,
                          help='Skip mapping analysis (default: run mapping)')
    parser_r.add_argument('--no-methylation', dest='methylation', action='store_false', default=True,
                          help='Skip methylation analysis (default: run methylation)')
    parser_r.set_defaults(func=cmd_r_analysis_only)

    # Accept common options before or after the subcommand without replacing
    # values already parsed by the parent parser.
    for command in (parser_pod5, parser_fastq, parser_nanotel, parser_align, parser_r):
        command.add_argument('--config', default=argparse.SUPPRESS, help='Path to workflow config JSON')
        command.add_argument('--output-dir', default=argparse.SUPPRESS, help='Base output directory')
        if command in (parser_nanotel, parser_r):
            command.add_argument('--organism', default=None,
                                 help='Reference key from config; default: saved organism')
        if command is not parser_align:
            mode = command.add_mutually_exclusive_group()
            mode.add_argument('--summary-only', dest='summary_only', action='store_true',
                              help='Write compact dashboard and workbook after filtering')
            mode.add_argument('--full', dest='summary_only', action='store_false',
                              help='Use Full mode (nanotel alone still performs detection only)')
            command.set_defaults(summary_only=None)
            command.add_argument('--include-km', action=argparse.BooleanOptionalAction, default=None,
                                 help='Include KM results; default: saved config setting')

    # Parse arguments
    args = parser.parse_args()

    # Execute command
    try:
        exit_code = args.func(args)
        sys.exit(exit_code)
    except (KeyboardInterrupt, WorkflowCancelled):
        print("\n\nWorkflow interrupted by user")
        sys.exit(130)
    except Exception as e:
        print(f"\n\nERROR: Workflow failed with exception: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
