"""Use the effective CLI resources, with a single legacy index fallback."""
from pathlib import Path
import shutil
from ..config import read_json


def task_definitions(resource):
    directory = resource / 'tasks'
    sources = directory.rglob('*.json') if directory.is_dir() else [resource / 'tasks.json']
    definitions = {}
    for path in sources:
        if path.is_file():
            definitions.update(read_json(path))
    return definitions


def overview_path(settings):
    primary = settings.resource_root() / 'Arknights-Tile-Pos/overview.json'
    if primary.is_file():
        return primary
    legacy = settings.data / 'MaaResource/resource/Arknights-Tile-Pos/overview.json'
    return legacy if legacy.is_file() else primary


def metadata(settings):
    path = overview_path(settings)
    if not path.is_file():
        return []
    rows = read_json(path)
    return [{**value, 'stageId': value.get('stageId', key)} for key, value in rows.items()]


def summary(settings):
    root = settings.resource_root()
    path = root / 'version.json'
    error = None
    try:
        version = read_json(path) if path.is_file() else {}
    except OSError as problem:
        version = {}
        error = str(problem)
    return {'path': str(root), 'overview': str(overview_path(settings)), 'version_error': error,
            'last_updated': version.get('last_updated'), 'activity': version.get('activity')}


def sync_resources(settings, source):
    from ..execution.runner import device_lock
    source = Path(source).expanduser().resolve()
    if (source / 'resource').is_dir():
        source = (source / 'resource').resolve()
    target = settings.resource_root().resolve()
    if source == target or source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError('Choose separate resource trees for source and destination')
    if not (source / 'version.json').is_file() or not (source / 'Arknights-Tile-Pos/overview.json').is_file():
        raise ValueError('Source requires version.json and Arknights-Tile-Pos/overview.json')
    with device_lock():
        shutil.copytree(source, target, dirs_exist_ok=True)
    return {'source': str(source), 'target': str(target), 'resources': summary(settings)}
