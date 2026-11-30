"""Local app configuration. Inputs stay outside the installed package."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

COMMIT = '20b7ccfcd7a6926bd74ff17601d9e864854c9d35'

@dataclass(frozen=True)
class Settings:
    wiki: Path
    index: Path
    bridge_root: Path | None = None
    bridge_data: Path | None = None
    rag_index: Path | None = None
    rag_model_cache: Path | None = None

    @classmethod
    def load(cls, file=None):
        path = Path(file or os.environ.get('PAWNSHOP_CONFIG', 'config.json')).resolve()
        raw = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
        def get(key, default=None):
            value = raw.get(key, default)
            return (path.parent / value).resolve() if value else None
        return cls(get('wiki', '../probably-stolen-wiki-offline'), get('index', '.local/wiki.sqlite'),
                   get('bridge_root'), get('bridge_data'), get('rag_index'), get('rag_model_cache'))
