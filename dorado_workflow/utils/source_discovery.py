"""Discover one project's inputs without descending into recalculated runs."""
import fnmatch
import os
import re
from pathlib import Path

RECALCULATED_FOLDER = "Recalculated results"


def barcode_directories(nanotel):
    """Find barcode folders in both current and legacy report layouts."""
    root = Path(nanotel)
    bases = [root, root / 'supporting_data']
    if root.name == 'nanotel':
        bases.append(root.parent / 'supporting_data')
    return sorted(folder for base in bases
                  for folder in base.glob('barcode*')
                  if folder.is_dir() and re.fullmatch(r'barcode\d+', folder.name, re.I))


def source_files(root, pattern="*"):
    root = Path(root)
    archives = []
    roots = [root]
    if root.name == 'nanotel':
        roots.append(root.parent / 'supporting_data')
    for directory, folders, files in (entry for base in roots for entry in os.walk(base)):
        parent = Path(directory)
        folders[:] = [name for name in folders
                      if name != RECALCULATED_FOLDER
                      and not (parent / name / "results/reports/post_analysis_source.json").is_file()
                      and not (parent / name / "reports/post_analysis_source.json").is_file()]
        for name in files:
            if name == 'source_data.zip' and parent.name == 'supporting_data':
                archives.append(parent / name)
            if fnmatch.fnmatch(name, pattern):
                yield parent / name

    from dorado_workflow.reports.storage.source_archive import archive_members
    for archive in archives:
        for source in archive_members(archive, pattern):
            if not source.path.is_file():
                yield source
