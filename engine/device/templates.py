"""Prepare the shared OCR bundle and resolve per-theme template variants."""
import shutil
from uuid import uuid4

from ..config import read_json, write_json
from ..operations.resources import OCR_MODELS, REQUIRED_TEMPLATES, task_definitions

_COMMON_TEMPLATES = {
    **REQUIRED_TEMPLATES,
    'story_skip': 'Battle/Plot/SkipThePreBattlePlot.png',
    'story_confirm': 'Battle/Plot/SkipThePreBattlePlotConfirm.png',
    'formation_card': 'Battle/Formation/BattleFormationOCRNameFlag.png',
}


def _copy_asset(source, target):
    if target.is_file():
        original, copied = source.stat(), target.stat()
        if original.st_size == copied.st_size and original.st_mtime_ns == copied.st_mtime_ns:
            return
    temporary = target.with_name(f'.{target.name}.{uuid4().hex}.tmp')
    try:
        shutil.copy2(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _native_index(root, bundle):
    if not root.is_dir():
        return {}
    path = bundle / 'template-index.json'
    version = root.parent / 'version.json'
    stamp = [root.stat().st_mtime_ns, version.stat().st_mtime_ns if version.is_file() else None]
    try:
        cached = read_json(path) if path.is_file() else {}
    except ValueError:
        cached = {}
    if not isinstance(cached, dict):
        cached = {}
    if cached.get('root') != str(root.resolve()) or cached.get('stamp') != stamp or not isinstance(cached.get('files'), dict):
        files = {}
        for template in sorted(root.rglob('*.png')):
            files.setdefault(template.name, str(template.relative_to(root)))
        cached = {'root': str(root.resolve()), 'stamp': stamp, 'files': files}
        write_json(path, cached)
    return {name: root / relative for name, relative in cached['files'].items()}


def recovery_assets(resource, theme):
    definitions = task_definitions(resource)
    result = {}
    for key, name, default_roi in (
            ('roguelike_pass', 'Roguelike@GamePass', [350, 0, 600, 350]),
            ('roguelike_failed', 'Roguelike@MissionFailedFlag2', [350, 0, 600, 350]),
            ('roguelike_score', 'RoguelikeSettlementConfirm', [580, 590, 130, 130]),
            ('roguelike_start', 'Roguelike@StartExplore', [950, 470, 330, 250]),
            ('roguelike_continue', 'Roguelike@Continue', [950, 470, 330, 250])):
        native = definitions.get(theme + '@' + name, {})
        base = definitions.get(name, {})
        template = native.get('template', theme + '@' + name + '.png')
        result[key] = (template, native.get('roi', base.get('roi', default_roi)))
    # Common resources, unlike the theme-specific hall and settlement templates above.
    result.update({
        'roguelike_back': ('Roguelike@ExitThenAbandon.png', [0, 0, 320, 160]),
        'roguelike_return': ('Return.png', [0, 0, 180, 80]),
        'roguelike_formation_confirm': ('Roguelike@FormationConfirm.png', [1015, 601, 265, 119]),
        'roguelike_formation_clear': ('RoguelikeQuickFormationClearAndReselect.png', [821, 608, 139, 112]),
        'roguelike_quick_formation': ('Roguelike@QuickFormation.png', [817, 0, 402, 146]),
        'roguelike_start_action': ('Roguelike@StartAction.png', [905, 593, 375, 127]),
        'battle_support': ('BattleSupportUnitFormation.png', [995, 248, 244, 167]),
        'battle_formation_clear': ('BattleQuickFormationClear.png', [334, 605, 286, 115]),
    })
    return result


def _native_templates(root, operator_level, recovery, theme):
    native = {
        'battle_hp': (['BattleHpFlag.png', 'BattleHpFlag2.png'], [400, 0, 650, 60]),
        'offline_confirm': ('OfflineConfirm.png', [310, 409, 648, 165]),
        'announcement_close': ('CloseAnno.png', [950, 0, 330, 220]),
        'announcement_close_alt': ('CloseAnnoTexas.png', [950, 0, 330, 220]),
        'announcement_close_special': ('CloseAnnoSpecialAccess.png', [950, 0, 330, 220]),
    }
    if operator_level:
        native.update({
            'elite_0': ('OperFilesElite0.png', [866, 235, 119, 88]),
            'elite_1': ('OperFilesElite1.png', [866, 235, 119, 88]),
            'elite_2': ('OperFilesElite2.png', [866, 235, 119, 88]),
            'level_enter': ('OperFilesEnterLevelUpButton.png', [1147, 109, 103, 70]),
            'level_max': ('OperFilesLevelMax.png', [974, 111, 76, 64]),
            'level_book_confirm': ('LevelUpPageConfirm.png', [1071, 425, 209, 134]),
            'level_confirm': ('LevelUpPageConfirm2.png', [1041, 533, 162, 143]),
        })
    if recovery:
        native.update(recovery_assets(root, theme))
    return native


def prepare_bundle(resource_root, bundle, operator_level, recovery, theme):
    # Called under vision-init.lock until the SDK has loaded the entire bundle.
    model = bundle / 'model/ocr'
    model.mkdir(parents=True, exist_ok=True)
    for src, name in OCR_MODELS:
        _copy_asset(resource_root / 'PaddleOCR' / src, model / name)
    images = bundle / 'image'
    images.mkdir(exist_ok=True)
    templates = {}
    template_rois = {}
    for name, source in _COMMON_TEMPLATES.items():
        original = resource_root / 'template' / source
        if original.is_file():
            _copy_asset(original, images / f'{name}.png')
            templates[name] = f'{name}.png'

    native = _native_templates(resource_root, operator_level, recovery, theme)
    files = _native_index(resource_root / 'template', bundle)
    for key, (sources, roi) in native.items():
        selected = []
        prefix = f'{theme}-{key}' if recovery and key.startswith('roguelike_') else key
        for index, filename in enumerate(sources if isinstance(sources, list) else [sources]):
            if filename not in files or not files[filename].is_file():
                continue
            suffix = f'-{index}' if index else ''
            asset = f'{prefix}{suffix}.png'
            _copy_asset(files[filename], images / asset)
            selected.append(asset)
        if selected:
            templates[key] = selected[0] if len(selected) == 1 else selected
            template_rois[key] = roi

    pipeline = bundle / 'pipeline/observe.json'
    if not pipeline.exists():
        write_json(pipeline, {'Observe': {'recognition': 'DirectHit', 'action': 'DoNothing'}})
    return templates, template_rois
