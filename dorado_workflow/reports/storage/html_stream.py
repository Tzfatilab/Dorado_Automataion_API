"""Spool full-read plot payloads while rendering the lightweight dashboard shell."""
import json
import os
from pathlib import Path
import re
import tempfile
from html import escape


class TrackSpool:
    def __init__(self, check_cancelled=None):
        self.check_cancelled = check_cancelled or (lambda: None)
        self.stream = tempfile.TemporaryFile('w+b')
        self.ranges = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()

    def add(self, read_id, data):
        self.check_cancelled()
        start = self.stream.tell()
        encoded = json.dumps(data, ensure_ascii=True, separators=(',', ':')).replace('<', chr(92)+'u003c')
        self.stream.write(('<script type="application/json" id="read-tracks-'+escape(read_id, quote=True)+'">').encode('utf-8'))
        self.stream.write(encoded.encode('utf-8'))
        self.stream.write(b'</script>')
        self.ranges.append((start, self.stream.tell()-start))
        return '<!--nanotel-track:'+str(len(self.ranges)-1)+'-->'

    def publish(self, destination, page):
        """Interleave the spool and HTML shell atomically, using bounded copies."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=destination.name+'.', suffix='.tmp', dir=destination.parent)
        seen = set()
        try:
            with os.fdopen(fd,'wb') as out:
                position = 0
                for marker in re.finditer(r'<!--nanotel-track:([0-9]+)-->',page):
                    self.check_cancelled()
                    out.write(page[position:marker.start()].encode('utf-8'))
                    number = int(marker[1])
                    if number in seen or number >= len(self.ranges):
                        raise ValueError('Invalid read-track spool reference')
                    seen.add(number)
                    start, remaining = self.ranges[number]
                    self.stream.seek(start)
                    while remaining:
                        self.check_cancelled()
                        block = self.stream.read(min(remaining,1024*1024))
                        if not block: raise ValueError('Incomplete read-track spool')
                        out.write(block);remaining-=len(block)
                    position = marker.end()
                out.write(page[position:].encode('utf-8'))
            if len(seen) != len(self.ranges):
                raise ValueError('Unused read-track spool records')
            self.check_cancelled();os.replace(name,destination)
        finally:
            Path(name).unlink(missing_ok=True)
