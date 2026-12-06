"""Private, process-local spill storage for imported full-read tracks.

Pickle is used only for objects written to this anonymous temporary file by the
same process. No user-supplied pickle or persisted project file is ever loaded.
"""
from collections import OrderedDict
from dataclasses import fields
import copy
import os
import pickle
import tempfile
from ..interactive.models import Fact, Evidence


class TrackStore:
    def __init__(self):
        self.stream = tempfile.TemporaryFile('w+b')
        self.cache = OrderedDict()

    def __deepcopy__(self, memo):
        return self  # Immutable source records may be shared by model snapshots.

    def put(self, fact):
        self.stream.seek(0,os.SEEK_END)
        position = self.stream.tell()
        pickle.dump((fact.value,fact.evidence),self.stream,protocol=pickle.HIGHEST_PROTOCOL)
        return StoredFact(fact,self,position)

    def get(self, position):
        if position not in self.cache:
            self.stream.seek(position)
            self.cache[position] = pickle.load(self.stream)
        self.cache.move_to_end(position)
        while len(self.cache)>2:
            self.cache.popitem(last=False)
        return self.cache[position]

    def close(self):
        self.cache.clear()
        self.stream.close()

    def spill(self, barcode):
        for read in barcode.reads:
            for kind in ('density','motifs'):
                fact = read.tracks.get(kind)
                if not fact or fact.status!='available' or isinstance(fact,StoredFact):
                    continue
                # Aggregate fields refer to the source files; exact per-hit row
                # evidence remains with the stored track and native exports.
                compact = [Evidence(source) for source in sorted({e.source_id for e in fact.evidence})]
                for item in [*read.metrics.values(),*(f for calls in read.calls.values() for f in calls.values())]:
                    if item.evidence is fact.evidence:
                        item.evidence = compact
                read.tracks[kind] = self.put(fact)


class StoredFact(Fact):
    def __init__(self, original, store, position):
        for field in fields(Fact):
            if field.name not in ('value','evidence'):
                setattr(self,field.name,getattr(original,field.name))
        self._store,self._position = store,position

    @property
    def value(self):
        return self._store.get(self._position)[0]

    @property
    def evidence(self):
        return self._store.get(self._position)[1]

    def __deepcopy__(self, memo):
        return Fact(**{field.name:copy.deepcopy(getattr(self,field.name),memo) for field in fields(Fact)})
