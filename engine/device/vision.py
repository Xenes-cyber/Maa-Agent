"""MaaFramework screenshot/OCR/template matching. Never uses desktop automation."""
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from ..artifacts.observations import (
    masked_frame,
    prepare_frame,
    public_frame,
    save_public_observation,
)
from ..battle.formation import (
    card_name,
    cells,
    empty_card,
    support_occupied,
    tab_evidence,
)
from ..battle.hard_stages import check_sandbox_gate
from ..config import RUNTIME, file_lock, option
from ..contracts import Observation, PageFacts
from ..errors import InterventionRequired, PendingOperation
from ..execution.cancellation import check_cancel
from ..operations.resources import metadata
from .recognition.battle import unlit_star_match
from .recognition.prompts import (
    ModalDismissals,
    defer_video_download,
    in_battle_dialogue_target,
    story_skip_matches,
)
from .recognition.roguelike import FORMATION_PAGES, possible_formation
from .recognition.sanity import home_sanity_extended_roi, home_sanity_roi
from .recognition.uid import home_uid_rois
from .state import (
    STAGE_CODE,
    extract_stage_codes,
    interpret,
    stage_difficulty,
    stage_matches,
)
from .templates import prepare_bundle


def wait(job, seconds=30):
    deadline = time.monotonic() + seconds
    while not job.done:
        if time.monotonic() >= deadline:
            raise PendingOperation('Framework operation timed out; do not blindly repeat inputs')
        time.sleep(.05)
    if not job.succeeded:
        raise RuntimeError('Framework operation failed')
    return job


def _capture_image(controller):
    image = wait(controller.post_screencap()).get()
    if image is None:
        raise ValueError('Expected normalized 1280x720 capture, received no image')
    if image.shape[:2] != (720, 1280):
        height, width = image.shape[:2]
        raise ValueError(f'Expected normalized 1280x720 capture, got {width}x{height}. '
                         'Use landscape 16:9 and check the emulator resolution before retrying')
    return image


def stage_header_evidence(words, metadata):
    """Infer codes only from header evidence; keep original OCR untouched."""
    return _resolve_stage_header(words, metadata) or []


def _resolve_stage_header(words, metadata):
    """None denotes contradictory evidence, distinct from an unreadable header."""
    header = [w for w in words if w.get('score', 0) >= .75
              and w['box'][0] >= 750 and 65 <= w['box'][1] <= 145]
    evidence = []
    direct_codes = set()
    prefixes = set()
    for word in header:
        text = word['text'].translate(str.maketrans({'—':'-', '–':'-'}))
        prefix = re.search(r'(?<![A-Z0-9-])((?:[A-Z]+\d*|\d+)(?:-[A-Z]+)*)-', ''.join(text.split()).upper())
        if prefix:
            prefixes.add(prefix[1])
        for code in extract_stage_codes(text):
            direct_codes.add(code)
            if word['score'] >= .8:
                evidence.append({**word, 'text':code, 'source_text':word['text'], 'source':'stage_header_ocr'})
    title_only = not direct_codes and not prefixes
    titles = {}
    for word in header:
        title = word['text']
        if word['score'] >= .8 and (not title_only or len(title) >= 2 and re.search(r'[\u4e00-\u9fff]', title)):
            titles.setdefault(title, word)
    candidates = [m for m in metadata if m.get('name') in titles and isinstance(m.get('code'), str) and m['code']
                  and (direct_codes or title_only or m['code'].rpartition('-')[0] in prefixes)]
    if len(direct_codes | {m['code'] for m in candidates}) > 1:
        return None
    if not direct_codes and len(candidates) > 1:
        # Different events can reuse both the code and the title.
        def same_family(key):
            return all(m.get(key) for m in candidates) and len({
                re.sub(r'^(?:main|tough|easy)(?:_|$)', '', m[key].split('#', 1)[0]) for m in candidates
            }) == 1

        if not (same_family('stageId') or same_family('levelId')):
            return None
    if candidates:
        code, word = candidates[0]['code'], titles[candidates[0]['name']]
        evidence.append({**word, 'text':code, 'source_text':word['text'], 'source':'stage_title_metadata'})
    return evidence


class ReadOnlyCapture:
    """Screenshot-only connection with the native input service disabled."""
    def __init__(self, settings):
        from maa.controller import AdbController
        from maa.define import (
            LoggingLevelEnum,
            MaaAdbInputMethodEnum,
            MaaAdbScreencapMethodEnum,
        )
        from maa.tasker import Tasker
        Tasker.set_stdout_level(LoggingLevelEnum.Off)
        self.settings = settings
        self.controller = AdbController(settings.adb, settings.device, input_methods=MaaAdbInputMethodEnum.Null,
                                        screencap_methods=MaaAdbScreencapMethodEnum.RawWithGzip | MaaAdbScreencapMethodEnum.Encode)
        wait(self.controller.post_connection())

    def capture(self, path, *, inspect_frame=None):
        path = Path(path)
        image = _capture_image(self.controller)
        observed_at = datetime.now(UTC).isoformat()
        # Pixel-only captures have no OCR page state; never persist an unmasked home UID region.
        if not hasattr(image, 'copy'):
            raise ValueError('Capture frame must support copying before masking UID regions')
        from PIL import Image
        path.parent.mkdir(parents=True, exist_ok=True)
        public_image = masked_frame(image, home_uid_rois())
        if public_image is None:
            raise ValueError('Capture frame could not be masked')
        Image.fromarray(public_image[:, :, ::-1]).save(path)
        from ..artifacts.retention import retention_checkpoint
        retention_checkpoint(protected=(path,), maa_debug_dir=self.settings.data / 'debug')
        frame = {'path': str(path.resolve()), 'observed_at': observed_at}
        if inspect_frame is not None:
            try:
                hud = inspect_frame(image)
                if hud:
                    frame['battle_hud'] = hud
            except Exception as error:
                frame['hud_error'] = str(error)
        return frame


def try_recover_non_battle(vision, observation, dismissals: ModalDismissals, *, cancel_paths=()) -> bool:
    """Invoke non-battle interrupt recovery only for real recoverable states and explicit boolean True."""
    if not isinstance(observation, dict):
        return False
    state = observation.get('state')
    in_login_flow = 'login_expired' in dismissals.actions and state in ('unknown', 'navigable_page')
    if not in_login_flow and state not in (
        'login_expired', 'login_title', 'data_sync_prompt', 'announcement',
        'daily_supplies', 'monthly_sign_in',
    ):
        return False
    recover = getattr(vision, 'recover_non_battle_interrupt', None)
    if not callable(recover):
        return False
    return recover(observation, dismissals, cancel_paths=cancel_paths) is True


class Vision(ReadOnlyCapture):
    def __init__(self, settings, *, readonly=False, operator_level=False, recovery=False, theme='JieGarden'):
        from maa.controller import AdbController
        from maa.resource import Resource
        from maa.tasker import Tasker
        from maa.toolkit import Toolkit
        Toolkit.init_option(str(RUNTIME / 'framework'))
        from maa.define import (
            LoggingLevelEnum,
            MaaAdbInputMethodEnum,
            MaaAdbScreencapMethodEnum,
        )
        Tasker.set_stdout_level(LoggingLevelEnum.Off)
        self.settings = settings
        self.readonly = readonly
        self.currency_retry_missing = True
        self.resource_root = settings.resource_root()
        bundle = RUNTIME / 'vision'
        with file_lock(RUNTIME / 'vision-init.lock', timeout=120):
            self.templates, self.template_rois = prepare_bundle(
                self.resource_root, bundle, operator_level, recovery, theme)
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
        if task is None or not task.node_id_list:
            raise RuntimeError(f'Framework {kind} recognition returned no task node')
        node = self.tasker.get_node_detail(task.node_id_list[-1])
        if node is None or node.recognition is None:
            raise RuntimeError(f'Framework {kind} recognition returned no node detail')
        return node.recognition

    def capture_battle(self, path):
        from contextlib import suppress

        from .recognition.battle import battle_hud

        def inspect(image):
            hud = battle_hud(self, image)
            if hud and callable(getattr(self, 'read_words', None)):
                with suppress(Exception):
                    for item in self.read_words((360, 12, 340, 62), image=image):
                        if item.get('score', 0) < .7:
                            continue
                        match = re.fullmatch(r'(\d{1,4})\s*/\s*(\d{1,4})',
                                             (item.get('text') or '').strip().replace('O', '0'))
                        if match:
                            hud = {**hud, 'kills': int(match[1]), 'total_kills': int(match[2])}
                            break
            return hud

        return self.capture(path, inspect_frame=inspect)

    @property
    def last_mask_boxes(self):
        return self._public_frame.mask_boxes

    def pixels(self, save=False, evidence_dir=None):
        image = _capture_image(self.controller)
        self.last_image = image
        result: Observation = {'state': 'unknown', 'observation_detail': 'pixels', 'words': [], 'matches': {},
                               'observed_at': datetime.now(UTC).isoformat(), 'screenshot': None}
        self._public_frame = prepare_frame(result)
        result = self._public_frame.observation
        if save:
            # Without OCR, page state is unknown; never persist an unmasked home UID region.
            if not hasattr(image, 'copy'):
                return result
            public_image = masked_frame(image, self.last_mask_boxes)
            return save_public_observation(public_image, result, evidence_dir or RUNTIME / 'observations',
                                           self.settings.data / 'debug')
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
        params = JTemplateMatch(template=templates, threshold=[.9] * len(templates), roi=region or (0, 0, 0, 0))
        result = self.recognize('TemplateMatch', params, image)
        return result.raw_detail.get('best') if result.hit else None

    def observe(self, save=True, evidence_dir=None, *, detail='full', name=None, maintain_cache=True,
                mask_uid_roi=None) -> Observation:
        from maa.pipeline import JOCR
        if detail not in ('full', 'state', 'story'):
            raise ValueError('Observation detail uses full, state or story')
        if name is not None and (not name or Path(name).name != name or name in ('.', '..') or '/' in name or '\\' in name):
            raise ValueError('Observation name requires one filename stem')
        image = _capture_image(self.controller)
        observed_at = datetime.now(UTC).isoformat()
        self.last_image = image
        ocr = self.recognize('OCR', JOCR(roi=(0,0,1280,720), threshold=.6), image)
        words = list(ocr.raw_detail.get('all', []))
        selected = {'battle', 'story_skip', 'story_confirm'} if detail == 'story' else set(self.templates) - {'formation_card', 'battle_hp'}
        matches = {key:self.match(key,image) for key in self.templates if key in selected}
        match_flags = {key: bool(value) for key, value in matches.items()}
        result: PageFacts = interpret(words, match_flags)
        if (result['state'] == 'settlement' and not match_flags.get('stars_3') and not match_flags.get('stars_2')
                and (unlit := unlit_star_match(image))):
            matches['stars_0'] = unlit
            result = interpret(words, {**match_flags, 'stars_0': True})
        if detail == 'full' and result['state'] in ('stage_ready', 'story_ready'):
            result = self._stage_details(image, words, match_flags, result)
        if detail == 'full' and result['state'] == 'formation':
            evidence, names = self.formation_evidence(image)
            words.extend(names)
            if evidence.get('formation_index') is None and (index := result.get('formation_index')) is not None:
                evidence.update(formation_index=index, formation_index_source='ocr')
            count = result.get('formation_count')
            support_matches_12 = (evidence.get('formation_support_occupied')
                                  and count is not None and count == evidence.get('formation_own_count')
                                  and any('/12' in w.get('text', '').replace(' ', '') for w in words if w.get('score', 0) >= .75))
            if result.get('formation_count_source') == 'conflicting_ocr_counts':
                evidence.update(formation_count=None, formation_count_source='conflicting_ocr_counts')
            elif count is not None and (slots := evidence.get('formation_count')) not in (None, count) and not support_matches_12:
                evidence = {**evidence, 'formation_count': None, 'formation_count_source': 'conflicting_slot_and_ocr_count',
                            'formation_ocr_count': count, 'formation_slot_count': slots}
            result = cast(PageFacts, {**result, **evidence})
        if detail == 'full' and result['state'] == 'navigable_page':
            # Hard-stage red/black badges can disappear in full-screen OCR.
            # A second pass isolates their white text, retaining only full H codes.
            import numpy as np
            darkest = image.min(axis=2)
            white = (darkest > 160) & ((image.max(axis=2).astype(int) - darkest) < 65)
            filtered = np.repeat((white*255).astype('uint8')[:,:,None],3,axis=2)
            extra = self.recognize('OCR',JOCR(roi=(0,100,1280,450),threshold=.85),filtered)
            words.extend(w for w in extra.raw_detail.get('all',[]) if w.get('score',0) >= .85 and re.fullmatch(r'H\d+-\d+',w.get('text','')))
            result = interpret(words, match_flags)
        if detail == 'full' and result['state'] == 'home':
            result = self._home_details(image, words, match_flags, result, observed_at, home_uid_rois(mask_uid_roi))
        observation: Observation = {
            **result, 'matches': matches, 'words': words,
            'observed_at': observed_at, 'observation_detail': detail, 'screenshot': None,
        }
        from ..operations.policy import attach_policy_reminders
        attach_policy_reminders(cast(dict, observation))
        if save and evidence_dir is None and str(option('MAA_AGENT_MAX_OBSERVATIONS', '')) == '0':
            save = False
        self._public_frame = prepare_frame(observation, mask_uid_roi)
        observation, mask_boxes = self._public_frame
        if save and mask_boxes:
            # Never persist an opaque capture that cannot be masked independently.
            save = hasattr(image, 'copy')
            if save:
                image = masked_frame(image, mask_boxes)
        if save:
            save_public_observation(image, observation, evidence_dir or RUNTIME / 'observations',
                                    self.settings.data / 'debug', name=name)
        elif maintain_cache:
            from ..artifacts.retention import retention_checkpoint
            retention_checkpoint(maa_debug_dir=self.settings.data / 'debug')
        return observation

    def _stage_details(self, image, words, match_flags, result: PageFacts) -> PageFacts:
        from maa.pipeline import JOCR
        if result.get('ap_cost') is None or result.get('sanity') is None:
            for roi, source in (((900,580,380,140), 'stage_ap_ocr'), ((850,0,430,100), 'stage_sanity_ocr')):
                regional = self.recognize('OCR', JOCR(roi=roi, threshold=.6), image)
                words.extend({**w, 'source': source} for w in regional.raw_detail.get('all', []))
        header = self.recognize('OCR', JOCR(roi=(750, 65, 500, 100), threshold=.8), image)
        regional_words = header.raw_detail.get('all', [])
        difficulties = {result.get('difficulty'), stage_difficulty(regional_words)}
        if not hasattr(self, '_stage_metadata'):
            self._stage_metadata = metadata(self.settings)
        evidence = _resolve_stage_header(words + regional_words, self._stage_metadata)
        words.extend(evidence or [])
        result = interpret(words, match_flags)
        if result['state'] == 'stage_ready' and result.get('ap_cost') is None:
            words.extend(self.cost_words(image))
            result = interpret(words, match_flags)
        if evidence is None:
            result['stage_text'] = []
        else:
            titles = result.get('stage_text', [])
            for entry in evidence:
                if entry['source'] == 'stage_title_metadata' and entry['source_text'] not in titles:
                    titles.append(entry['source_text'])
        if result['state'] == 'stage_ready':
            difficulties.add(result.get('difficulty'))
            difficulties.discard(None)
            result['difficulty'] = 'conflict' if len(difficulties) > 1 else next(iter(difficulties), None)
        return result

    def _home_details(self, image, words, match_flags, result: PageFacts, observed_at, uid_rois=()) -> PageFacts:
        if result.get('sanity') is None and home_sanity_roi(words) is None:
            for contrast in (False, True):
                words.extend(self.read_words((600, 0, 680, 350), contrast=contrast, image=image))
                result = interpret(words, match_flags)
                if result.get('sanity') is not None or home_sanity_roi(words) is not None:
                    break
        numeric_roi = home_sanity_roi(words)
        if numeric_roi is not None:
            flags = {**match_flags, 'home_sanity_checked': True}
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
        from ..accounts.currency import FIELDS, observations
        protected = uid_rois or home_uid_rois()

        def currency_words():
            for word in words:
                x, y, w, h = word['box']
                if not any(x < left + width and x + w > left and y < top + height and y + h > top
                           for left, top, width, height in protected):
                    yield word

        currency = observations(currency_words(), observed_at)
        for field, value in currency.items():
            if value['value'] is None and (value['has_numeric_hint'] or getattr(self, 'currency_retry_missing', False)):
                roi = FIELDS[field]['roi']
                for contrast in (False, True):
                    extra = self.read_words(roi, contrast=contrast, image=image)
                    words.extend({**word, 'source': 'home_currency_ocr', 'read_pass': 'contrast' if contrast else 'normal'} for word in extra)
                currency[field] = observations(currency_words(), observed_at)[field]
        result['currency_observations'] = currency
        result['currencies'] = {key: value['value'] for key, value in currency.items()}
        return result

    def click_match(self, match):
        from ..accounts.guard import assert_clear
        assert_clear()
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: select a controller operation for input')
        if not match or 'box' not in match:
            raise ValueError('No matched target')
        x,y,w,h = match['box']
        wait(self.controller.post_click(x+w//2,y+h//2))

    def formation_evidence(self, image):
        from maa.pipeline import JTemplateMatch
        evidence = tab_evidence(image)
        occupied, empty, unknown, names = [], [], [], []
        template = self.templates.get('formation_card')
        for number, level_roi, name_roi in cells():
            marker = template is not None and self.recognize('TemplateMatch', JTemplateMatch(
                template=[template], threshold=[.82], roi=level_roi), image).hit
            if not marker and empty_card(image, number):
                empty.append(number)
                continue
            source = 'formation_name_region' if marker else 'formation_unknown_slot_ocr'
            found = self.read_words(name_roi, image=image)
            names.extend({**w, 'source': source, 'formation_slot': number} for w in found)
            line = sorted((w for w in found if w['text'].strip()), key=lambda w: w['box'][0])
            name = ''.join(w['text'].replace(' ', '') for w in line)
            confidence = min((w.get('score', 0) for w in line), default=0)
            if len(line) > 1:
                names.append({'text': name, 'score': confidence, 'box': list(name_roi),
                              'source': source, 'formation_slot': number})
            if marker or (confidence >= .8 and card_name(name)):
                occupied.append(number)
            else:
                unknown.append(number)
        support = support_occupied(image)
        own_count = len(occupied) if not unknown else None
        total_count = own_count + int(support) if own_count is not None else None
        evidence.update(formation_count=total_count,
                        formation_own_count=own_count,
                        formation_support_occupied=support,
                        formation_count_source='card_markers_and_empty_slots' if not unknown else 'unconfirmed_slots',
                        formation_occupied_slots=occupied, formation_empty_slots=empty,
                        formation_unknown_slots=unknown)
        return evidence, names

    def cost_words(self, image):
        import numpy as np
        from maa.pipeline import JOCR
        from PIL import Image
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
        import numpy as np
        from maa.pipeline import JOCR
        from PIL import Image, ImageFilter, ImageOps
        image = image if image is not None else wait(self.controller.post_screencap()).get()
        x, y, width, height = roi
        crop = Image.fromarray(image[y:y + height, x:x + width]).convert('L')
        enlarged = ImageOps.autocontrast(crop).resize((width * 2, height * 2))
        views = (ImageOps.invert(enlarged), enlarged.filter(ImageFilter.MinFilter(3)))
        words = []
        for index, view in enumerate(views):
            pixels = np.repeat(np.asarray(view)[:, :, None], 3, axis=2)
            detail = self.recognize('OCR', JOCR(roi=(0, 0, width * 2, height * 2), threshold=.6), pixels)
            for word in detail.raw_detail.get('all', []):
                bx, by, bw, bh = word['box']
                words.append({**word, 'box': [x + bx // 2, y + by // 2, max(1, bw // 2), max(1, bh // 2)],
                              'source': 'operator_identity_preprocessed', 'view': index})
        return words

    def story_step(self, cancel_paths=()):
        """Advance only a recognized story button or its explicit confirmation."""
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: story handling sends input')
        check_cancel(cancel_paths)
        observation = self.observe(save=False, detail='story')
        check_cancel(cancel_paths)
        words = observation.get('words', [])
        matches = observation.get('matches', {})
        skips = story_skip_matches(words)
        if observation['state'] == 'sanity_prompt':
            raise ValueError('sanity_prompt: medicine and stone consumption remain disabled')
        if observation['state'] == 'video_resource_prompt':
            choice = defer_video_download(words)
            if choice is not None:
                self.click_match(choice)
                return True
            return False
        if observation['state'] == 'story_confirm':
            confirmed = matches.get('story_confirm')
            if confirmed:
                self.click_match(confirmed)
                return True
            buttons = [w for w in words if w.get('score', 0) >= .85
                       and w['text'].replace(' ', '') in ('确认', '确定', '跳过', '确认跳过', '✓', '√', '✔')
                       and w['box'][0] >= 640 and w['box'][1] >= 300]
            if len(buttons) == 1:
                self.click_match(buttons[0])
                return True
        elif matches.get('story_skip') and observation['state'] in ('story', 'story_dialogue'):
            self.click_match(matches['story_skip'])
            return True
        elif skips and (observation.get('story_available') or observation['state'] == 'story_dialogue'):
            self.click_match(skips[0])
            return True
        elif observation['state'] == 'story_dialogue':
            dialogue = [w for w in words if w.get('score', 0) >= .7
                        and w['box'][1] >= 380 and w['box'][2] >= 150]
            target = (max(dialogue, key=lambda w: w['box'][2]) if dialogue else
                      in_battle_dialogue_target(words, {k: bool(v) for k, v in matches.items()}))
            if target is not None:
                self.click_match(target)
                return True
        return False

    def recover_non_battle_interrupt(self, observation, dismissals: ModalDismissals, *, cancel_paths=()) -> bool:
        """Auto-recover login expiry, title START, data sync, and daily popups outside combat."""
        if getattr(self, 'readonly', False):
            return False
        state = observation.get('state')
        dismissals.observe(state)
        if 'login_expired' in dismissals.actions and state in ('unknown', 'navigable_page'):
            text = (observation.get('recognized_text') or '').upper()
            if state == 'unknown' or any(cue in text for cue in ('RHODES', '正在同步', '正在连接', '加载中', 'START')):
                time.sleep(.5)
                return True
        if state not in ('login_expired', 'login_title', 'data_sync_prompt', 'announcement',
                         'daily_supplies', 'monthly_sign_in'):
            return False
        if len(dismissals.actions) >= 8:
            raise InterventionRequired('recovery_limit: non-battle interrupt persisted after 8 dismissals')
        target = dismissals.target(observation)
        if dismissals.waiting(state, target):
            time.sleep(.5)
            return True
        if target is None:
            raise InterventionRequired(f'recovery_target_not_verified: inspect {state} modal controls')
        check_cancel(cancel_paths)
        self.click_match(target)
        dismissals.record(state, target)
        time.sleep(1.0)
        return True

    def _switch_stage_difficulty(self, observation, code: str, difficulty: str | None, cancel_paths=()):
        if difficulty not in ('standard', 'adverse'):
            return observation
        actual = observation.get('difficulty')
        if actual == difficulty or actual == 'conflict':
            return observation
        target_label = '险地作战' if difficulty == 'adverse' else '标准作战'
        candidates = [
            w for w in observation.get('words', [])
            if w.get('score', 0) >= .75 and target_label in (w.get('text') or '').replace(' ', '')
            and (w['box'][0] >= 600 and (w['box'][1] >= 560 or w['box'][1] <= 240))
        ]
        if not candidates:
            return observation
        best = max(candidates, key=lambda item: item.get('score', 0))
        check_cancel(cancel_paths)
        self.click_match(best)
        time.sleep(1.0)
        check_cancel(cancel_paths)
        refreshed = self.observe()
        if refreshed['state'] == 'stage_ready' and stage_matches(code, refreshed.get('stage_text', [])):
            return refreshed
        return observation

    def open_stage(self, code, *, cancel_paths=(), difficulty=None):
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
        switched_map_env = False
        dismissals = ModalDismissals([])
        prefix = code.partition('-')[0]
        hard_stage = re.fullmatch(r'H\d+', prefix)
        effective_diff = 'adverse' if (hard_stage and difficulty is None) else difficulty
        for attempt in range(22):
            check_cancel(cancel_paths)
            observation = self.observe()
            check_cancel(cancel_paths)
            if try_recover_non_battle(self, observation, dismissals, cancel_paths=cancel_paths):
                continue
            if observation['state'] == 'home':
                raise InterventionRequired('chapter_map_not_verified: stage searches the current chapter map; use navigate CODE --route FILE or inspect the activity entrance first')
            if observation['state'] in ('unknown', 'navigable_page', 'stage_ready'):
                check_sandbox_gate(code, observation, clicked_candidate)
            if observation['state'] in ('stage_ready', 'story_ready'):
                if stage_matches(code, observation.get('stage_text', [])):
                    if observation['state'] == 'stage_ready' and difficulty in ('standard', 'adverse'):
                        observation = self._switch_stage_difficulty(observation, code, difficulty, cancel_paths)
                    return {**observation, 'stage_verified':True}
                if closed_drawer or clicked_candidate:
                    raise ValueError('different_stage_open: close the stage drawer and inspect the map')
                wait(self.controller.post_click(200, 200))
                closed_drawer = True
                time.sleep(1)
                continue
            if observation['state'] == 'sandbox_assumptions':
                wait(self.controller.post_click(58, 45))
                time.sleep(1)
                continue
            if observation['state'] in ('in_battle','formation','failure','settlement','battle_report','sanity_prompt'):
                raise ValueError('unsafe_page_for_stage_navigation')
            if observation['state'] == 'unknown':
                time.sleep(.5)
                continue
            all_words = observation.get('words', [])
            if not switched_map_env and effective_diff in ('adverse', 'standard'):
                # EP 9-14 maps expose H-stages and adverse stages only when switched to 磨难险地.
                desired_env = '磨难险地' if effective_diff == 'adverse' else '标准环境'
                current_env = '标准环境' if effective_diff == 'adverse' else '磨难险地'
                raw_compact = ''.join((w.get('text') or '').replace(' ', '') for w in all_words if w.get('score', 0) >= .75)
                env_btn = next((w for w in all_words if w.get('score', 0) >= .8
                                and desired_env in (w.get('text') or '').replace(' ', '')), None)
                if env_btn is not None:
                    self.click_match(env_btn)
                    switched_map_env = True
                    previous_codes = None
                    time.sleep(1.0)
                    continue
                if hard_stage and current_env in raw_compact:
                    cur_btn = next((w for w in all_words if w.get('score', 0) >= .8
                                    and current_env in (w.get('text') or '').replace(' ', '')), None)
                    if cur_btn is not None:
                        self.click_match(cur_btn)
                        switched_map_env = True
                        previous_codes = None
                        time.sleep(1.0)
                        continue
            words = [w for w in observation.get('words', []) if w.get('score',0) >= .85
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
                raise InterventionRequired(f'chapter_map_not_verified: evidence={observation["screenshot"]}')
            time.sleep(1)
        raise ValueError('stage_navigation_limit: target not verified')

    def home(self, timeout=30, *, evidence_dir=None, name=None, cancel_paths=(), settle_seconds=0, mask_uid_roi=None):
        if getattr(self, 'readonly', False):
            raise ValueError('readonly_connection: home navigation sends input')
        deadline = time.monotonic() + timeout
        actions = 0
        home_since = None
        dismissals = ModalDismissals([])
        observation = {}
        while time.monotonic() < deadline:
            check_cancel(cancel_paths)
            if mask_uid_roi is None:
                observation = self.observe(evidence_dir=evidence_dir, name=name)
            else:
                observation = self.observe(save=False, maintain_cache=False, mask_uid_roi=mask_uid_roi)
                evidence, image = public_frame(self, observation, include_image=True, explicit_roi=mask_uid_roi)
                save_public_observation(image, evidence, evidence_dir or RUNTIME / 'observations',
                                        self.settings.data / 'debug', name=name)
                observation['screenshot'] = evidence.get('screenshot')
            check_cancel(cancel_paths)
            if time.monotonic() >= deadline:
                break
            state = observation['state']
            dismissals.observe(state)
            if state == 'home':
                if settle_seconds:
                    if home_since is None:
                        home_since = time.monotonic()
                    if time.monotonic() - home_since < settle_seconds:
                        time.sleep(.5)
                        continue
                return observation
            home_since = None
            if state == 'android_desktop':
                raise InterventionRequired('game_not_in_foreground: restore Arknights from the emulator desktop before continuing')
            if state == 'in_battle':
                raise InterventionRequired('battle_active: home recovery does not abandon combat')
            if 'login_expired' in dismissals.actions and state in ('unknown', 'navigable_page'):
                time.sleep(.5)
                continue
            if state in FORMATION_PAGES or ('roguelike_return' in getattr(self, 'templates', {}) and possible_formation(observation)):
                raise InterventionRequired('formation_resume_required: inspect the preserved formation before resuming')
            navigation = observation.get('matches', {})
            limit = 5 + sum(state_name in dismissals.actions for state_name in ('login_expired', 'login_title'))
            if actions >= limit:
                raise ValueError(f'recovery_limit: homepage not verified after {limit} actions')
            if state == 'base_exit_confirm' or (state not in ('login_expired', 'login_title')
                                                and '离开罗德岛基建' in observation.get('recognized_text', '')):
                buttons = [w for w in observation.get('words', []) if w.get('score', 0) >= .8
                           and w.get('text', '').strip() in ('确认', '确定', '离开', '退出')
                           and 640 <= w['box'][0] <= 1050 and 420 <= w['box'][1] <= 580]
                if len(buttons) == 1:
                    self.click_match(buttons[0])
                else:
                    wait(self.controller.post_click(843, 495))
            elif state in ('login_expired', 'login_title', 'data_sync_prompt', 'announcement', 'daily_supplies',
                           'monthly_sign_in', 'roguelike_notes_update',
                           'roguelike_tutorial', 'roguelike_interview_subpage'):
                target = dismissals.target(observation)
                if dismissals.waiting(state, target):
                    time.sleep(.5)
                    continue
                if target is None:
                    raise InterventionRequired('recovery_target_not_verified: inspect the current modal before home navigation')
                self.click_match(target)
                dismissals.record(state, target)
                if state in ('login_expired', 'login_title', 'data_sync_prompt', 'monthly_sign_in', 'announcement'):
                    settle_seconds = max(2, settle_seconds)
            elif state in ('settlement','battle_report','failure'):
                wait(self.controller.post_click(1200,620))
            elif state in ('roguelike_map', 'roguelike_rewards', 'roguelike_battle_report',
                           'roguelike_hall_active', 'roguelike_hall_fresh') and navigation.get('roguelike_back'):
                self.click_match(navigation['roguelike_back'])
            elif navigation.get('home_entry'):
                self.click_match(navigation['home_entry'])
            elif navigation.get('menu'):
                self.click_match(navigation['menu'])
            else:
                if state == 'unknown':
                    time.sleep(.5)
                    continue
                raise InterventionRequired(f'unknown_page: no safe home target; evidence={observation["screenshot"]}')
            actions += 1
            time.sleep(1)
        raise ValueError(f'home_transition_timeout: state={observation.get("state", "unknown")}; evidence={observation.get("screenshot")}')
