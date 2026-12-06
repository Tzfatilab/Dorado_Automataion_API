"""Bounded-memory storage for native numeric report sources, outside Excel."""
from pathlib import Path, PurePosixPath, PureWindowsPath
import fnmatch
import hashlib
import os
import re
import zipfile
from .saved_sources import ArchivedDetail
from .archive import member_path

ARCHIVE = 'source_data.zip'


class ArchivedSource(ArchivedDetail):
    """Native source member retaining its original logical project path."""
    @property
    def path(self):
        return self.archive.parent.parent / self.member

    def __str__(self):
        return str(self.path)

    def is_file(self):
        return self.archive.is_file()

    def exists(self):
        with zipfile.ZipFile(self.archive) as book:
            return self.member in book.namelist()

    def resolve(self):
        return self.path

    def as_posix(self):
        return self.path.as_posix()

    def relative_to(self, root):
        return self.path.relative_to(root)

    def is_relative_to(self, root):
        return self.path.is_relative_to(root)

    def with_name(self, name):
        return type(self)(self.archive, str(Path(self.member).with_name(name)).replace(chr(92), '/'))

    def open(self, mode='r', encoding='utf-8-sig', newline=None):
        from contextlib import contextmanager
        import io
        @contextmanager
        def stream():
            with zipfile.ZipFile(self.archive) as book, book.open(self.member) as data:
                if 'b' in mode:
                    yield data
                else:
                    with io.TextIOWrapper(data, encoding=encoding, newline=newline) as text:
                        yield text
        return stream()


def archive_members(path, pattern='*'):
    with zipfile.ZipFile(path) as book:
        names = book.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Duplicate native source archive members')
        for info in book.infolist():
            parts = PurePosixPath(info.filename)
            if parts.is_absolute() or PureWindowsPath(info.filename).drive or '..' in parts.parts or chr(92) in info.filename:
                raise ValueError('Unsafe native source archive member')
            if not info.is_dir() and fnmatch.fnmatch(Path(info.filename).name, pattern):
                yield ArchivedSource(path, info.filename)


def pack_sources(results_root, check_cancelled=None):
    """Publish a verified ZIP before removing byte-identical native intermediates.

    Sequence, alignment and per-read track files have their existing storage;
    this archive contains numeric populations, original figures and metadata.
    """
    from dorado_workflow.utils.source_discovery import source_files
    from .source_tables import table_name
    check_cancelled = check_cancelled or (lambda: None)
    root = Path(results_root).resolve()
    nanotel = root / 'nanotel'
    nanotel.mkdir(parents=True, exist_ok=True)
    destination = root / 'supporting_data' / ARCHIVE
    sources = {}
    for path in source_files(nanotel):
        if not isinstance(path, Path):
            continue
        name = path.name
        selected = (bool(table_name(name)) or name == 'report_sources.json'
                    or name == 'nanotel_analysis_report.txt'
                    or bool(re.fullmatch(r'barcode[0-9]+_(analysis\.json|results\.txt)', name))
                    or (name.endswith('.plotly.json') and '_telomere_' in name))
        if selected:
            if path.is_symlink() and not path.resolve().is_file():
                raise ValueError('Unavailable native source: '+str(path))
            sources[path.relative_to(root).as_posix()] = path
    legacy = nanotel / 'supporting_data' / ARCHIVE
    if not sources and not legacy.is_file():
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    legacy_stamp = (legacy.stat().st_mtime_ns, legacy.stat().st_size) if legacy.is_file() else None
    temporary = destination.with_suffix('.partial.zip')
    digests = {}
    def copy(src, dst):
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024*1024), b''):
            check_cancelled();dst.write(block);digest.update(block)
        return digest.digest()
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as out:
            archives = [path for path in (destination, legacy) if path.is_file()]
            copied = set()
            for previous_path in archives:
                with zipfile.ZipFile(previous_path) as previous:
                    for info in previous.infolist():
                        member_path(previous_path.parent.parent, info.filename)
                        name = (previous_path.parent.parent / info.filename).relative_to(root).as_posix()
                        if not info.is_dir() and name not in sources and name not in copied:
                            with previous.open(info) as src, out.open(name,'w',force_zip64=True) as dst:
                                digests[name] = copy(src,dst)
                            copied.add(name)
            for name, path in sources.items():
                with path.open('rb') as src, out.open(name,'w',force_zip64=True) as dst:
                    digests[name] = copy(src,dst)
        with zipfile.ZipFile(temporary) as verify:
            for name, expected in digests.items():
                with verify.open(name) as stream:
                    h=hashlib.sha256()
                    for block in iter(lambda:stream.read(1024*1024),b''):
                        check_cancelled();h.update(block)
                    if h.digest()!=expected:raise ValueError('Native source archive verification failed: '+name)
        check_cancelled();os.replace(temporary,destination)
        if legacy_stamp is not None and legacy.is_file() and (legacy.stat().st_mtime_ns, legacy.stat().st_size) == legacy_stamp:
            legacy.unlink()  # Every retained member was copied and hash-verified above.
        for name,path in sources.items():
            check_cancelled()
            # Source references may point outside this project; only unlink the
            # local file/link after its exact bytes have been verified in ZIP.
            if path.parent.resolve().is_relative_to(root):path.unlink()
    finally:
        temporary.unlink(missing_ok=True)
    return destination
