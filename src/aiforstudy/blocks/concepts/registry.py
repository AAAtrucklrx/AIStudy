"""Run-local concepts. The ordered lesson stages are the sole writer."""
from pathlib import Path
import unicodedata

from ...core.digest import digest_of
from ...core.jsonio import read_json, write_json_atomic
from ...errors import ContractError


FILENAME = 'concept_registry.json'


def _name_key(name):
    return ''.join(unicodedata.normalize('NFKC', name).casefold().split())


class ConceptRegistry:
    def __init__(self, path, entries):
        self.path = path
        self.entries = entries

    @classmethod
    def load(cls, path):
        path = Path(path)
        if path.is_symlink():
            raise ContractError(f'概念表不能是符号链接：{path}')
        return cls(path, read_json(path)['concepts'] if path.is_file() else [])

    def through(self, units):
        """Project only completed positions visible to the caller."""
        units = set(units)
        return [row for row in self.entries if row['introduced_in'] in units]

    def discard_units(self, units):
        units = set(units)
        entries = [row for row in self.entries if row['introduced_in'] not in units]
        if entries != self.entries:
            write_json_atomic(self.path, {'concepts': entries})
            self.entries = entries

    def register_unit_concepts(self, unit_id, items):
        """Append new names and return the ID selected for each normalized name."""
        known = {}
        for row in self.entries:
            known[_name_key(row['name'])] = row['id']
            for alias in row.get('aliases') or ():
                known.setdefault(_name_key(alias), row['id'])
        resolved = {}
        added = []
        for item in items:
            name, summary = item.get('name'), item.get('summary')
            if not isinstance(name, str) or not isinstance(summary, str) or not summary.strip():
                continue
            key = _name_key(name)
            if not key:
                continue
            if key not in known:
                cid = 'C-' + digest_of(key).split(':', 1)[1][:20]
                row = {'id': cid, 'name': name.strip(), 'summary': summary.strip(),
                       'introduced_in': unit_id}
                aliases = item.get('aliases')
                if isinstance(aliases, list):
                    aliases = list(dict.fromkeys(alias.strip() for alias in aliases
                        if isinstance(alias, str) and alias.strip()))
                    if aliases:
                        row['aliases'] = aliases
                added.append(row)
                known[key] = cid
            resolved[key] = known[key]
        if added:
            entries = [*self.entries, *added]
            write_json_atomic(self.path, {'concepts': entries})
            self.entries = entries
        return resolved

    def as_reader_map(self, concept_ids=None):
        return {row['id']: {'name': row['name'], 'brief': row['summary'],
                           'explanation': row['summary'],
                           'occurrences': [{'unit_id': row['introduced_in'], 'title': row['introduced_in'],
                                            'role': 'introduced'}]}
                for row in self.entries if concept_ids is None or row['id'] in concept_ids}
