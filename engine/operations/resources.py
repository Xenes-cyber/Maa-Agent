"""Use the effective CLI resources, with a single legacy index fallback."""
import shutil
from pathlib import Path

from ..config import read_json

OCR_MODELS = (
    ('det/inference.onnx', 'det.onnx'),
    ('rec/inference.onnx', 'rec.onnx'),
    ('rec/keys.txt', 'keys.txt'),
)
REQUIRED_TEMPLATES = {
    'menu': 'QuickSwitch/Menu.png',
    'home_entry': 'QuickSwitch/Home.png',
    'battle': 'Battle/BattleFlag/BattleOfficiallyBegin.png',
    'stars_3': 'Battle/StageDrops/StageDrops-Stars-3.png',
    'stars_2': 'Battle/StageDrops/StageDrops-Stars-2.png',
}


def missing_assets(root):
    required = [f'PaddleOCR/{source}' for source, _ in OCR_MODELS]
    required.extend(f'template/{source}' for source in REQUIRED_TEMPLATES.values())
    return [path for path in required if not (root / path).is_file()]


def task_definitions(resource):
    directory = resource / 'tasks'
    sources = directory.rglob('*.json') if directory.is_dir() else [resource / 'tasks.json']
    definitions = {}
    for path in sources:
        if path.is_file():
            definitions.update(read_json(path))
    return definitions


def _offline_overview():
    """Resolve map data without requiring an ADB executable or a device profile."""
    from ..config import (
        cli_directory,
        cli_environment_paths,
        cli_executable,
        local_options,
        project_path,
    )
    local = local_options()
    env = cli_environment_paths(local)
    data = Path(env['MAA_DATA_DIR']).expanduser().resolve() if env.get('MAA_DATA_DIR') else None
    root = env.get('MAA_AGENT_RESOURCE_DIR') or local.get('MAA_AGENT_RESOURCE_DIR')
    if root:
        primary = project_path(root) / 'Arknights-Tile-Pos/overview.json'
        if primary.is_file():
            return primary
    else:
        try:
            primary = cli_directory(cli_executable(local), 'resource', env) / 'Arknights-Tile-Pos/overview.json'
        except ValueError:
            if data is None:
                raise
            return data / 'MaaResource/resource/Arknights-Tile-Pos/overview.json'
    if not primary.is_file() and data is None:
        data = cli_directory(cli_executable(local), 'data', env)
    return _preferred_index(primary, data)


def _preferred_index(primary, directory):
    if primary.is_file() or directory is None:
        return primary
    legacy = directory / 'MaaResource/resource/Arknights-Tile-Pos/overview.json'
    return legacy if legacy.is_file() else primary


def overview_path(settings):
    if settings is None:
        return _offline_overview()
    return _preferred_index(settings.resource_root() / 'Arknights-Tile-Pos/overview.json', settings.data)


def metadata(settings):
    path = overview_path(settings)
    if not path.is_file():
        return []
    rows = read_json(path)
    if not isinstance(rows, dict) or any(
            not isinstance(row, dict) or not isinstance(row.get('stageId', key), str)
            or any(row.get(field) is not None and not isinstance(row[field], str)
                   for field in ('code', 'name', 'levelId')) for key, row in rows.items()):
        raise ValueError(f'Invalid map index: {path}')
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
    from ..execution.ownership import device_lock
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
