"""MaaFramework screenshot/OCR/template matching. Never uses desktop automation."""
from datetime import datetime, timezone
import shutil
import re
import time
from uuid import uuid4
from pathlib import Path
from .config import RUNTIME, option, write_json, file_lock
from .state import interpret, STAGE_CODE, stage_matches, story_skip_matches, defer_video_download, home_sanity_roi, home_sanity_extended_roi
from .resources import metadata
from .formation import tab_evidence, cells, empty_card
from .cancellation import check_cancel


def wait(job, seconds=30):
    deadline = time.monotonic() + seconds
    while not job.done:
        if time.monotonic() >= deadline:
            raise TimeoutError('Framework operation timed out; do not blindly repeat inputs')
        time.sleep(.05)
    if not job.succeeded:
        raise RuntimeError('Framework operation failed')
    return job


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
    import json
    if not root.is_dir():
        return {}
    path = bundle / 'template-index.json'
    version = root.parent / 'version.json'
    stamp = [root.stat().st_mtime_ns, version.stat().st_mtime_ns if version.is_file() else None]
    try:
        cached = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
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


def stage_header_evidence(words, metadata):
    """Infer codes only from header evidence; keep original OCR untouched."""
    header = [w for w in words if w.get('score', 0) >= .75
              and w['box'][0] >= 750 and 65 <= w['box'][1] <= 145]
    evidence = []
    direct_codes = set()
    prefixes = set()
    for word in header:
        text = word['text'].translate(str.maketrans({'—':'-', '–':'-'}))
        prefix = re.match(r'((?:[A-Z]+\d*|\d+)(?:-[A-Z]+)*)-', text)
        if prefix:
            prefixes.add(prefix[1])
        if word['score'] >= .8 and re.fullmatch(r'(?:[A-Z]+\d*|\d+)(?:-[A-Z]+)*-[\d|Il]+', text):
            start, _, suffix = text.rpartition('-')
            code = start + '-' + suffix.translate(str.maketrans({'|':'1','I':'1','l':'1'}))
            direct_codes.add(code)
            evidence.append({**word, 'text':code, 'source_text':word['text'], 'source':'stage_header_ocr'})
    titles = [w for w in header if w['score'] >= .8]
    candidates = {(m.get('code'), m.get('name')) for m in metadata
                  if isinstance(m.get('code'), str) and m['code'].rpartition('-')[0] in prefixes
                  and any(w['text'] == m.get('name') for w in titles)}
    codes = {code for code, _ in candidates}
    if len(direct_codes) > 1 or len(codes) > 1 or (codes and direct_codes and codes != direct_codes):
        return []
    if len(candidates) == 1:
        code, title = next(iter(candidates))
        word = next(w for w in titles if w['text'] == title)
        evidence.append({**word, 'text':code, 'source_text':word['text'], 'source':'stage_title_metadata'})
    return evidence


class ReadOnlyCapture:
    """Screenshot-only connection with the native input service disabled."""
    def __init__(self, settings):
        from maa.controller import AdbController
        from maa.define import MaaAdbInputMethodEnum, MaaAdbScreencapMethodEnum, LoggingLevelEnum
        from maa.tasker import Tasker
        Tasker.set_stdout_level(LoggingLevelEnum.Off)
        self.settings = settings
        self.controller = AdbController(settings.adb, settings.device, input_methods=MaaAdbInputMethodEnum.Null,
                                        screencap_methods=MaaAdbScreencapMethodEnum.RawWithGzip | MaaAdbScreencapMethodEnum.Encode)
        wait(self.controller.post_connection())

    def capture(self, path):
        from PIL import Image
        path = Path(path)
        image = wait(self.controller.post_screencap()).get()
        observed_at = datetime.now(timezone.utc).isoformat()
        if image is None or image.shape[:2] != (720, 1280):
            raise ValueError('Expected normalized 1280x720 capture')
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(image[:, :, ::-1]).save(path)
        from .storage import retention_checkpoint
        retention_checkpoint(protected=(path,), maa_debug_dir=self.settings.data / 'debug')
        return {'path': str(path.resolve()), 'observed_at': observed_at}


class Vision(ReadOnlyCapture):
    def __init__(self, settings, *, readonly=False, operator_level=False, recovery=False, theme='JieGarden'):
        from maa.controller import AdbController
        from maa.resource import Resource
        from maa.tasker import Tasker
        from maa.toolkit import Toolkit
        Toolkit.init_option(str(RUNTIME / 'framework'))
        from maa.define import LoggingLevelEnum, MaaAdbInputMethodEnum, MaaAdbScreencapMethodEnum
        Tasker.set_stdout_level(LoggingLevelEnum.Off)
        self.settings = settings
        self.readonly = readonly
        self.currency_retry_missing = True
        self.resource_root = settings.resource_root()
        bundle = RUNTIME / 'vision'
        with file_lock(RUNTIME / 'vision-init.lock', timeout=120):
            model = bundle / 'model/ocr'
            model.mkdir(parents=True, exist_ok=True)
            for src, name in [('det/inference.onnx','det.onnx'), ('rec/inference.onnx','rec.onnx'), ('rec/keys.txt','keys.txt')]:
                source = self.resource_root / 'PaddleOCR' / src
                target = model / name
                _copy_asset(source, target)
            (bundle / 'image').mkdir(exist_ok=True)
            self.templates = {}
            self.template_rois = {}
            for name, source in {'menu':'QuickSwitch/Menu.png', 'home_entry':'QuickSwitch/Home.png',
                                 'battle':'Battle/BattleFlag/BattleOfficiallyBegin.png',
                                 'stars_3':'Battle/StageDrops/StageDrops-Stars-3.png',
                                 'stars_2':'Battle/StageDrops/StageDrops-Stars-2.png',
                                 'story_skip':'Battle/Plot/SkipThePreBattlePlot.png',
                                 'story_confirm':'Battle/Plot/SkipThePreBattlePlotConfirm.png',
                                 'formation_card':'Battle/Formation/BattleFormationOCRNameFlag.png'}.items():
                original = self.resource_root / 'template' / source
                if original.is_file():
                    _copy_asset(original, bundle / 'image' / f'{name}.png')
                    self.templates[name] = f'{name}.png'
            native = {'offline_confirm': ('OfflineConfirm.png', [310, 409, 648, 165]),
                      'announcement_close': ('CloseAnno.png', [950, 0, 330, 220]),
                      'announcement_close_alt': ('CloseAnnoTexas.png', [950, 0, 330, 220]),
                      'announcement_close_special': ('CloseAnnoSpecialAccess.png', [950, 0, 330, 220])}
            if operator_level:
                native.update({'elite_0': ('OperFilesElite0.png', [866, 235, 119, 88]),
                          'elite_1': ('OperFilesElite1.png', [866, 235, 119, 88]),
                          'elite_2': ('OperFilesElite2.png', [866, 235, 119, 88]),
                          'level_enter': ('OperFilesEnterLevelUpButton.png', [1147, 109, 103, 70]),
                          'level_max': ('OperFilesLevelMax.png', [974, 111, 76, 64]),
                          'level_book_confirm': ('LevelUpPageConfirm.png', [1071, 425, 209, 134]),
                          'level_confirm': ('LevelUpPageConfirm2.png', [1041, 533, 162, 143])})
            if recovery:
                from .roguelike import recovery_assets
                native.update(recovery_assets(self.resource_root, theme))
            if native:
                files = _native_index(self.resource_root / 'template', bundle)
                for key, (filename, roi) in native.items():
                    selected = []
                    filenames = filename if isinstance(filename, list) else [filename]
                    for index, filename in enumerate(filenames):
                        if filename not in files or not files[filename].is_file():
                            continue
                        suffix = f'-{index}' if index else ''
                        asset = f'{theme}-{key}{suffix}.png' if recovery and key.startswith('roguelike_') else f'{key}{suffix}.png'
                        _copy_asset(files[filename], bundle / 'image' / asset)
                        selected.append(asset)
                    if selected:
                        self.templates[key] = selected[0] if len(selected) == 1 else selected
                        self.template_rois[key] = roi
            if not (bundle / 'pipeline/observe.json').exists():
                write_json(bundle / 'pipeline/observe.json', {'Observe': {'recognition':'DirectHit','action':'DoNothing'}})
            self.resource = Resource()
            wait(self.resource.post_bundle(bundle))
        methods = {'input_methods': MaaAdbInputMethodEnum.Null,
                   'screencap_methods': MaaAdbScreencapMethodEnum.RawWithGzip | MaaAdbScreencapMethodEnum.Encode} if readonly else {}
        self.controller = AdbController(settings.adb, settings.device, **methods)
        wait(self.controller.post_connection())
        self.tasker = Tasker()
        self.tasker.bind(self.resource, self.controller)
        if not self.tasker.inited:
            raise RuntimeError('Framework tasker not initialized')

    def recognize(self, kind, params, image):
        task = wait(self.tasker.post_recognition(kind, params, image)).get()
        node = self.tasker.get_node_detail(task.node_id_list[-1])
        return node.recognition

    def pixels(self, save=False, evidence_dir=None):
        image = wait(self.controller.post_screencap()).get()
        if image is None or image.shape[:2] != (720, 1280):
            raise ValueError('Expected normalized 1280x720 capture')
        self.last_image = image
        result = {'state': 'unknown', 'observation_detail': 'pixels', 'words': [], 'matches': {},
                  'observed_at': datetime.now(timezone.utc).isoformat(), 'screenshot': None}
        if save:
            from PIL import Image
            folder = evidence_dir or RUNTIME / 'observations'
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / (uuid4().hex + '.png')
            Image.fromarray(image[:, :, ::-1]).save(path)
            result['screenshot'] = str(path)
            write_json(path.with_suffix('.json'), result)
            from .storage import retention_checkpoint
            retention_checkpoint(protected=(path,), maa_debug_dir=self.settings.data / 'debug')
        return result

    def match(self, name, image):
        from maa.pipeline import JTemplateMatch
        if name not in self.templates:
            return None
        if name == 'formation_card':
            return None
        regions = {'menu':(190,0,160,140), 'home_entry':(0,180,180,190), 'battle':(1100,0,180,100),
                   'stars_3':(50,270,250,100), 'stars_2':(50,270,250,100),
                   'story_skip':(1000,0,280,120), 'story_confirm':(640,300,560,350)}
        region = regions.get(name, getattr(self, 'template_rois', {}).get(name))
        templates = self.templates[name] if isinstance(self.templates[name], list) else [self.templates[name]]
        result = self.recognize('TemplateMatch', JTemplateMatch(template=templates, threshold=[.9] * len(templates), roi=region), image)
        return result.raw_detail.get('best') if result.hit else None

    def observe(self, save=True, evidence_dir=None, *, detail='full', name=None):
        from maa.pipeline import JOCR
        from PIL import Image
        if detail not in ('full', 'state', 'story'):
            raise ValueError('Observation detail uses full, state or story')
        if name is not None and (not name or Path(name).name != name or name in ('.', '..') or '/' in name or '\\' in name):
            raise ValueError('Observation name requires one filename stem')
        image = wait(self.controller.post_screencap()).get()
        observed_at = datetime.now(timezone.utc).isoformat()
        self.last_image = image
        if image is None or image.shape[:2] != (720,1280):
            raise ValueError('Expected normalized 1280x720 capture; refusing coordinate assumptions')
        ocr = self.recognize('OCR', JOCR(roi=(0,0,1280,720), threshold=.6), image)
        words = ocr.raw_detail.get('all', [])
        selected = {'battle', 'story_skip', 'story_confirm'} if detail == 'story' else set(self.templates) - {'formation_card'}
        matches = {key:self.match(key,image) for key in self.templates if key in selected}
        result = interpret(words, {key:bool(value) for key,value in matches.items()})
        if detail == 'full' and result['state'] in ('stage_ready', 'story_ready'):
            if result.get('ap_cost') is None or result.get('sanity') is None:
                for roi, source in (((900,580,380,140), 'stage_ap_ocr'), ((850,0,430,100), 'stage_sanity_ocr')):
                    regional = self.recognize('OCR', JOCR(roi=roi, threshold=.6), image)
                    words.extend({**w, 'source': source} for w in regional.raw_detail.get('all', []))
            header = self.recognize('OCR',JOCR(roi=(750,65,500,100),threshold=.8),image)
            if not hasattr(self, '_stage_metadata'):
                self._stage_metadata = metadata(self.settings)
            words.extend(stage_header_evidence(words + header.raw_detail.get('all', []), self._stage_metadata))
            result = interpret(words,{key:bool(value) for key,value in matches.items()})
            if result['state'] == 'stage_ready' and result.get('ap_cost') is None:
                words.extend(self.cost_words(image))
                result = interpret(words, {key: bool(value) for key, value in matches.items()})
        if detail == 'full' and result['state'] == 'home':
            if result.get('sanity') is None and home_sanity_roi(words) is None:
                for contrast in (False, True):
                    words.extend(self.read_words((600, 0, 680, 350), contrast=contrast, image=image))
                    result = interpret(words, {key: bool(value) for key, value in matches.items()})
                    if result.get('sanity') is not None or home_sanity_roi(words) is not None:
                        break
            numeric_roi = home_sanity_roi(words)
            if numeric_roi is not None:
                flags = {**{key: bool(value) for key, value in matches.items()}, 'home_sanity_checked': True}
                for contrast in (False, True):
                    words.extend({**word, 'source': 'home_sanity_value_ocr',
                                  'read_pass': 'contrast' if contrast else 'normal'} for word in
                                 self.read_words(numeric_roi, contrast=contrast, image=image))
                    result = interpret(words, flags)
                    if result.get('sanity') is not None:
                        break
                result['sanity_roi'] = numeric_roi
                extended = home_sanity_extended_roi(words, image)
                if extended is not None:
                    for contrast in (False, True):
                        words.extend({**word, 'source': 'home_sanity_wide_ocr',
                                      'read_pass': 'contrast' if contrast else 'normal'} for word in
                                     self.read_words(extended, contrast=contrast, image=image))
                    result = interpret(words, flags)
                    result.update(sanity_roi=numeric_roi, sanity_extended_roi=extended)
            from .currency import observations, FIELDS
            currency = observations(words, observed_at)
            for field, value in currency.items():
                if value['value'] is None and (value['has_numeric_hint'] or getattr(self, 'currency_retry_missing', False)):
                    roi = FIELDS[field]['roi']
                    for contrast in (False, True):
                        extra = self.read_words(roi, contrast=contrast, image=image)
                        words.extend({**word, 'source': 'home_currency_ocr', 'read_pass': 'contrast' if contrast else 'normal'} for word in extra)
                    currency[field] = observations(words, observed_at)[field]
            result['currency_observations'] = currency
            result['currencies'] = {key: value['value'] for key, value in currency.items()}
        if detail == 'full' and result['state'] == 'formation':
            evidence, names = self.formation_evidence(image)
            words.extend(names)
            for field in ('formation_index', 'formation_count'):
                if evidence.get(field) is None and result.get(field) is not None:
                    evidence[field] = result[field]
                    evidence[field + '_source'] = 'ocr'
            result.update(evidence)
        if detail == 'full' and result['state'] == 'navigable_page':
            # Hard-stage red/black badges can disappear in full-screen OCR.
            # A second pass isolates their white text, retaining only full H codes.
            import numpy as np
            white = (image.min(axis=2) > 160) & ((image.max(axis=2).astype(int)-image.min(axis=2)) < 65)
            filtered = np.repeat((white*255).astype('uint8')[:,:,None],3,axis=2)
            extra = self.recognize('OCR',JOCR(roi=(0,100,1280,450),threshold=.85),filtered)
            words.extend(w for w in extra.raw_detail.get('all',[]) if w.get('score',0) >= .85 and re.fullmatch(r'H\d+-\d+',w.get('text','')))
            result = interpret(words,{key:bool(value) for key,value in matches.items()})
        result['matches'] = matches
        result['words'] = words
        result['observed_at'] = observed_at
        result['observation_detail'] = detail
        if save and evidence_dir is None and str(option('MAA_AGENT_MAX_OBSERVATIONS', '')) == '0':
            save = False
        if not save:
            result['screenshot'] = None
            from .storage import retention_checkpoint
            retention_checkpoint(maa_debug_dir=self.settings.data / 'debug')
            return result
        folder = evidence_dir or RUNTIME / 'observations'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{name or uuid4().hex}.png'
        Image.fromarray(image[:,:,::-1]).save(path)
        result['screenshot'] = str(path)
        write_json(path.with_suffix('.json'), result)
        from .storage import retention_checkpoint
        retention_checkpoint(protected=(path,), maa_debug_dir=self.settings.data / 'debug')
        return result

    def click_match(self, match):
        from .guard import assert_clear
        assert_clear()
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: select a controller operation for input')
        if not match or 'box' not in match:
            raise ValueError('No matched target')
        x,y,w,h = match['box']
        wait(self.controller.post_click(x+w//2,y+h//2))

    def formation_evidence(self, image):
        from maa.pipeline import JTemplateMatch, JOCR
        evidence = tab_evidence(image)
        occupied, empty, unknown, names = [], [], [], []
        if 'formation_card' not in self.templates:
            evidence.update(formation_count=None, formation_count_source='card_template_unavailable')
            return evidence, names
        for number, level_roi, name_roi in cells():
            match = self.recognize('TemplateMatch', JTemplateMatch(
                template=[self.templates['formation_card']], threshold=[.82], roi=level_roi), image)
            if match.hit:
                occupied.append(number)
                detail = self.recognize('OCR', JOCR(roi=name_roi, threshold=.6), image)
                found = detail.raw_detail.get('all', [])
                names.extend(found)
                line = sorted([w for w in found if w.get('score', 0) >= .6], key=lambda w: w['box'][0])
                if len(line) > 1:
                    names.append({'text': ''.join(w['text'].replace(' ', '') for w in line),
                                  'score': min(w['score'] for w in line), 'box': list(name_roi),
                                  'source': 'formation_name_region'})
            elif empty_card(image, number):
                empty.append(number)
            else:
                unknown.append(number)
        evidence.update(formation_count=len(occupied) if not unknown else None,
                        formation_count_source='card_markers_and_empty_slots' if not unknown else 'unconfirmed_slots',
                        formation_occupied_slots=occupied, formation_empty_slots=empty,
                        formation_unknown_slots=unknown)
        return evidence, names

    def cost_words(self, image):
        from maa.pipeline import JOCR
        from PIL import Image
        import numpy as np
        crop = image[645:720, 1020:1280]
        enlarged = np.asarray(Image.fromarray(crop).resize((780, 225)))
        grey = enlarged.mean(axis=2)
        filtered = np.repeat(((grey > 150) * 255).astype('uint8')[:, :, None], 3, axis=2)
        result = []
        for view in (enlarged, filtered):
            detail = self.recognize('OCR', JOCR(roi=(0, 0, 780, 225), threshold=.55), view)
            for word in detail.raw_detail.get('all', []):
                text = word.get('text', '').strip()
                if re.fullmatch(r'[-−]?\d{1,3}', text):
                    x, y, width, height = word['box']
                    result.append({**word, 'box': [1020 + x // 3, 645 + y // 3,
                                                  max(1, width // 3), max(1, height // 3)],
                                   'source': 'stage_ap_zoom_ocr'})
        return result

    def read_words(self, roi, contrast=False, image=None):
        from maa.pipeline import JOCR
        if image is None:
            image = wait(self.controller.post_screencap()).get()
        if contrast:
            import numpy as np
            white = (image.min(axis=2) > 150) & ((image.max(axis=2).astype(int) - image.min(axis=2)) < 80)
            image = np.repeat((white * 255).astype('uint8')[:, :, None], 3, axis=2)
        return self.recognize('OCR', JOCR(roi=tuple(roi), threshold=.6), image).raw_detail.get('all', [])

    def identity_words(self, roi, image=None):
        """Enlarge low-contrast name strokes and inspect both polarities."""
        from maa.pipeline import JOCR
        from PIL import Image, ImageOps, ImageFilter
        import numpy as np
        image = image if image is not None else wait(self.controller.post_screencap()).get()
        x, y, width, height = roi
        crop = Image.fromarray(image[y:y + height, x:x + width]).convert('L')
        enlarged = ImageOps.autocontrast(crop).resize((width * 2, height * 2))
        views = (ImageOps.invert(enlarged), enlarged.filter(ImageFilter.MinFilter(3)))
        words = []
        for view in views:
            pixels = np.repeat(np.asarray(view)[:, :, None], 3, axis=2)
            detail = self.recognize('OCR', JOCR(roi=(0, 0, width * 2, height * 2), threshold=.6), pixels)
            for word in detail.raw_detail.get('all', []):
                bx, by, bw, bh = word['box']
                words.append({**word, 'box': [x + bx // 2, y + by // 2, max(1, bw // 2), max(1, bh // 2)],
                              'source': 'operator_identity_preprocessed'})
        return words

    def story_step(self, cancel_paths=()):
        """Advance only a recognized story button or its explicit confirmation."""
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: story handling sends input')
        check_cancel(cancel_paths)
        observation = self.observe(save=False, detail='story')
        check_cancel(cancel_paths)
        skips = story_skip_matches(observation.get('words', []))
        if observation['state'] == 'sanity_prompt':
            raise ValueError('sanity_prompt: medicine and stone consumption remain disabled')
        if observation['state'] == 'video_resource_prompt':
            choice = defer_video_download(observation.get('words', []))
            if choice is not None:
                self.click_match(choice)
                return True
            return False
        if observation['state'] == 'story_confirm':
            confirmed = observation.get('matches', {}).get('story_confirm')
            if confirmed:
                self.click_match(confirmed)
                return True
            buttons = [w for w in observation['words'] if w.get('score', 0) >= .85
                       and w['text'].replace(' ', '') in ('确认', '确定', '跳过', '确认跳过', '✓', '√', '✔')
                       and w['box'][0] >= 640 and w['box'][1] >= 300]
            if len(buttons) == 1:
                self.click_match(buttons[0])
                return True
        elif observation.get('matches', {}).get('story_skip') and observation['state'] in ('story', 'story_dialogue'):
            self.click_match(observation['matches']['story_skip'])
            return True
        elif skips and (observation.get('story_available') or observation['state'] == 'story_dialogue'):
            self.click_match(skips[0])
            return True
        elif observation['state'] == 'story_dialogue':
            dialogue = [w for w in observation['words'] if w.get('score', 0) >= .7
                        and w['box'][1] >= 380 and w['box'][2] >= 150]
            if dialogue:
                self.click_match(max(dialogue, key=lambda w: w['box'][2]))
                return True
        return False

    def open_stage(self, code, *, cancel_paths=()):
        """Open a stage within the current chapter; never press Start Operation."""
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: stage navigation sends input')
        code = code.upper().strip()
        if not re.fullmatch(STAGE_CODE, code):
            raise ValueError('Invalid stage code')
        direction = -1
        previous_codes = None
        repeated = 0
        closed_drawer = False
        clicked_candidate = False
        prefix = code.partition('-')[0]
        hard_stage = re.fullmatch(r'H\d+', prefix)
        for attempt in range(18):
            check_cancel(cancel_paths)
            observation = self.observe()
            check_cancel(cancel_paths)
            if observation['state'] == 'home':
                raise ValueError('chapter_map_not_verified: stage searches the current chapter map; use navigate CODE --route FILE or inspect the activity entrance first')
            if observation['state'] in ('stage_ready', 'story_ready'):
                if stage_matches(code, observation['stage_text']):
                    return {**observation, 'stage_verified':True}
                if closed_drawer or clicked_candidate:
                    raise ValueError('different_stage_open: close the stage drawer and inspect the map')
                wait(self.controller.post_click(200, 200))
                closed_drawer = True
                time.sleep(1)
                continue
            if observation['state'] in ('in_battle','formation','failure','settlement','battle_report'):
                raise ValueError('unsafe_page_for_stage_navigation')
            if observation['state'] == 'unknown':
                time.sleep(.5)
                continue
            words = [w for w in observation['words'] if w.get('score',0) >= .85
                     and '解锁' not in w.get('text', '') and '通关' not in w.get('text', '')]
            enter = next((w for w in words if w['text'] == '前往章节'),None)
            target = next((w for w in words if w['text'].replace(' ','') == code),None)
            # Stylized hard-stage badges sometimes OCR only the chapter prefix.
            # This is only a candidate click: stage-ready title must still match fully.
            if target is None and hard_stage:
                prefix_matches = [w for w in words if w['text'].rstrip('-') == prefix and w['box'][1] >= 100]
                if len(prefix_matches) == 1:
                    target = prefix_matches[0]
            if enter:
                self.click_match(enter)
            elif target:
                self.click_match(target)
                clicked_candidate = True
            elif codes := tuple(sorted(w['text'] for w in words if re.fullmatch(STAGE_CODE, w['text']))):
                repeated = repeated + 1 if codes == previous_codes else 0
                previous_codes = codes
                if direction == -1 and (repeated >= 2 or attempt >= 7):
                    direction = 1
                    repeated = 0
                elif direction == 1 and repeated >= 2:
                    break
                if attempt == 17:
                    break
                # Search both directions; the requested stage may precede the current one.
                start,end = (1050,300) if direction == -1 else (300,1050)
                wait(self.controller.post_swipe(start,360,end,360,500))
            else:
                raise ValueError(f'chapter_map_not_verified: evidence={observation["screenshot"]}')
            time.sleep(1)
        raise ValueError('stage_navigation_limit: target not verified')

    def home(self, timeout=30, *, evidence_dir=None, name=None, cancel_paths=(), settle_seconds=0):
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: home navigation sends input')
        deadline = time.monotonic() + timeout
        actions = 0
        home_since = None
        closed_modals = set()
        observation = {}
        while time.monotonic() < deadline:
            check_cancel(cancel_paths)
            observation = self.observe(evidence_dir=evidence_dir, name=name)
            check_cancel(cancel_paths)
            if time.monotonic() >= deadline:
                break
            state = observation['state']
            if state == 'home':
                if settle_seconds:
                    if home_since is None:
                        home_since = time.monotonic()
                    if time.monotonic() - home_since < settle_seconds:
                        time.sleep(.5)
                        continue
                return observation
            home_since = None
            if state == 'in_battle':
                raise ValueError('battle_active: home recovery does not abandon combat')
            if actions >= 5:
                raise ValueError('recovery_limit: homepage not verified after 5 actions')
            if state == 'base_exit_confirm' or '离开罗德岛基建' in observation.get('recognized_text', ''):
                buttons = [w for w in observation.get('words', []) if w.get('score', 0) >= .8
                           and w.get('text', '').strip() in ('确认', '确定', '离开', '退出')
                           and 640 <= w['box'][0] <= 1050 and 420 <= w['box'][1] <= 580]
                if len(buttons) == 1:
                    self.click_match(buttons[0])
                else:
                    wait(self.controller.post_click(843, 495))
            elif state in ('data_sync_prompt', 'announcement', 'daily_supplies', 'monthly_sign_in', 'roguelike_notes_update',
                           'roguelike_tutorial', 'roguelike_interview_subpage'):
                if state in ('monthly_sign_in', 'roguelike_notes_update', 'roguelike_tutorial') and state in closed_modals:
                    time.sleep(.5)
                    continue
                from .recovery import modal_target
                target = modal_target(observation)
                if target is None:
                    raise ValueError('recovery_target_not_verified: inspect the current modal before home navigation')
                self.click_match(target)
                closed_modals.add(state)
                if state in ('data_sync_prompt', 'monthly_sign_in', 'announcement'):
                    settle_seconds = max(2, settle_seconds)
            elif state in ('settlement','battle_report','failure'):
                wait(self.controller.post_click(1200,620))
            elif state in ('roguelike_map', 'roguelike_rewards', 'roguelike_battle_report',
                           'roguelike_hall_active', 'roguelike_hall_fresh') and observation.get('matches', {}).get('roguelike_back'):
                self.click_match(observation['matches']['roguelike_back'])
            elif observation.get('matches', {}).get('home_entry'):
                self.click_match(observation['matches']['home_entry'])
            elif observation.get('matches', {}).get('menu'):
                self.click_match(observation['matches']['menu'])
            else:
                if state == 'unknown':
                    time.sleep(.5)
                    continue
                raise ValueError(f'unknown_page: no safe home target; evidence={observation["screenshot"]}')
            actions += 1
            time.sleep(1)
        raise ValueError(f'home_transition_timeout: state={observation.get("state", "unknown")}; evidence={observation.get("screenshot")}')
