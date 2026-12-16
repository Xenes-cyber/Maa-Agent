"""Exercise the installed SDK with a synthetic frame and an offline controller."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_regions():
    from unittest.mock import Mock

    import numpy as np
    from maa_agent.device.recognition.battle import battle_hud
    from maa_agent.device.recognition.sanity import home_sanity_extended_roi
    from maa_agent.device.ui_session import color_targets

    image = np.full((720, 1280, 3), 140, dtype=np.uint8)
    # Two diagonally touching areas at opposite ROI edges must stay separate.
    image[10:12, 20:24] = image[12:14, 24:28] = [255, 128, 0]
    targets = color_targets(image, {'roi': [20, 10, 8, 4], 'color': 'blue'})
    if [(t['box'], t['area']) for t in targets] != [([20, 10, 4, 2], 8), ([24, 12, 4, 2], 8)]:
        raise RuntimeError(f'Unexpected color regions: {targets}')
    words = [{'text': '理智/210', 'box': [778, 230, 103, 33], 'score': .99}]
    for brightness in (0, 255):
        image[150:200, 745:754] = brightness
        roi = home_sanity_extended_roi(words, image)
        if not roi or roi[0] != 742:
            raise RuntimeError(f'Unexpected extended sanity ROI: {roi}')
    observer = Mock()
    observer.match.return_value = None
    observer.read_words.return_value = [{'text': 'I', 'score': .8}]
    image[14:44, 680:710] = [255, 205, 0]
    if battle_hud(observer, image) or observer.read_words.called:
        raise RuntimeError('A blue region alone cannot identify a life counter')
    image[18:42, 758:762] = image[39:42, 754:766] = [0, 0, 255]
    if battle_hud(observer, image) != {'source': 'colored_counter', 'life_points': 1}:
        raise RuntimeError('Missed a single-stem life counter')


def check_doctor_frames(root):
    from unittest.mock import patch

    import numpy as np
    from maa_agent.config import Settings
    from maa_agent.operations import doctor

    class OfflineObserver:
        def __init__(self, settings, *, readonly):
            assert readonly

        def observe(self):
            self.last_image = next(images)
            return {'state': 'unknown', 'screenshot': None}

    black = np.zeros((720, 1280, 3), dtype=np.uint8)
    dark = black.copy()
    dark[20:40, 20:80] = 48
    settings = Settings(root / 'offline.exe', root, root / 'disabled.exe', 'offline', resources=root)
    with patch.object(Settings, 'load', return_value=settings), \
            patch.object(doctor, '_command', side_effect=lambda args, *a: 'Physical size: 1280x800' if args[-1] == 'size' else 'device'), \
            patch.object(doctor, 'summary', return_value={}), \
            patch.object(doctor, 'missing_assets', return_value=[]), \
            patch('maa_agent.execution.ownership.adb_paths', return_value={'status': 'aligned'}), \
            patch('maa_agent.device.vision.Vision', OfflineObserver):
        for frames, status in [([dark], 'passed'), ([black, dark], 'warning'), ([black, black + 4], 'failed')]:
            images = iter(frames)
            report = doctor.diagnose(observe=True)
            quality = next(row for row in report['checks'] if row['name'] == 'capture_quality')
            assert quality['status'] == status and report['ok'] == (status != 'failed'), report
            assert quality['detail']['frames'] == len(frames) and next(images, None) is None
            resolution = next(row for row in report['checks'] if row['name'] == 'resolution')
            if status == 'failed':
                assert resolution['status'] == 'warning' and resolution['detail']['source'] == 'physical'
            else:
                assert resolution['status'] == 'passed' and 'fix' not in resolution
                assert resolution['detail']['source'] == 'capture' and resolution['detail']['landscape_16_9']
                assert resolution['detail']['height'] == 720 and resolution['detail']['reported']['height'] == 800
            if status != 'passed':
                assert quality['fix']


def check_formation_frames(observer, frame, controls_by_file):
    from maa_agent.device.recognition.roguelike import formation_return_target
    from maa_agent.device.state import interpret
    from maa_agent.device.templates import recovery_assets

    assets = recovery_assets(observer.settings.data, 'Mizuki')
    names = ['roguelike_return', 'roguelike_formation_confirm', 'roguelike_formation_clear',
             'roguelike_quick_formation', 'roguelike_start_action']
    observer.templates = dict(zip(names, controls_by_file, strict=True))
    observer.template_rois = {key: assets[key][1] for key in names}
    for state, controls in [('roguelike_operator_list', names[1:3]), ('roguelike_formation', names[3:])]:
        frame.fill(0)
        for key in controls:
            x, y, _, _ = observer.template_rois[key]
            frame[y + 5:y + 29, x + 5:x + 37] = controls_by_file[observer.templates[key]]
        for visible in (False, True):
            if visible:
                frame[20:44, 30:62] = controls_by_file[observer.templates['roguelike_return']]
            matches = {key: observer.match(key, frame) for key in names}
            observation = {**interpret([], matches), 'matches': matches}
            target = formation_return_target(observation)
            if visible and (observation['state'] != state or not target or target['box'] != [30, 20, 32, 24]):
                raise RuntimeError(f'Missing verified {state} return arrow')
            if not visible and (observation['state'] == state or target):
                raise RuntimeError('Formation recovery accepted an absent arrow')
    frame.fill(0)


def check_uid_frames(observer):
    from types import SimpleNamespace
    from unittest.mock import patch

    from maa_agent.device.recognition.uid import (
        DEFAULT_HOME_UID_ROI,
        observe_uid_frames,
        uid_sha256,
        verify_uid_frames,
    )

    digits = ''.join(('12', '3456', '78'))
    labels = iter([
        [{'text': 'ID: ' + digits, 'box': [24, 620, 180, 24], 'score': .99}],
        [{'text': digits, 'box': [92, 620, 112, 24], 'score': .95},
         {'text': 'UID：', 'box': [24, 620, 58, 24], 'score': .99}],
    ])

    # Use the offline controller and Vision's real state/ROI passes with synthetic OCR.
    def recognize(kind, params, image):
        assert kind == 'OCR' and image is observer.last_image
        if params.roi == (0, 0, 1280, 720):
            words = [{'text': text, 'box': [900, y, 120, 32], 'score': .99}
                     for text, y in [('公开招募', 400), ('干员寻访', 465), ('仓库', 540)]]
        else:
            assert params.roi == DEFAULT_HOME_UID_ROI
            words = next(labels)
        return SimpleNamespace(raw_detail={'all': words})

    with patch.object(observer, 'templates', {}), patch.object(observer, 'recognize', recognize):
        frames = observe_uid_frames(observer)
    result = verify_uid_frames(frames, expected_uid_sha256=uid_sha256(digits))
    assert result['status'] == 'matched' and result['can_write'] and not result['game_input']
    assert result['frames_checked'] == 2 and result['observed_uid_masked'] == '12****78'
    assert digits not in json.dumps(result) and 'uid_sha256' not in result


def run(root):
    from types import SimpleNamespace
    from unittest.mock import patch

    import numpy as np
    from maa.controller import CustomController
    from maa.define import LoggingLevelEnum
    from maa.library import Library
    from maa.pipeline import JTemplateMatch
    from maa.resource import Resource
    from maa.tasker import Tasker
    from maa.toolkit import Toolkit
    from maa_agent.config import write_json
    from maa_agent.device.vision import Vision, wait
    from PIL import Image

    check_regions()
    check_doctor_frames(root)
    template = np.random.default_rng(7).integers(0, 256, (24, 32, 3), dtype=np.uint8)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[200:224, 300:332] = template

    class OfflineController(CustomController):
        def connect(self):
            return True

        def request_uuid(self):
            return 'maa-agent-offline-sdk-check'

        def screencap(self):
            return frame.copy()

    Toolkit.init_option(str(root / 'framework'))
    Tasker.set_stdout_level(LoggingLevelEnum.Off)
    (root / 'bundle/image').mkdir(parents=True)
    Image.fromarray(template[:, :, ::-1]).save(root / 'bundle/image/sdk-template.png')
    controls = {f'control-{index}.png': np.roll(template, index, axis=1) for index in range(5)}
    for name, control in controls.items():
        Image.fromarray(control[:, :, ::-1]).save(root / 'bundle/image' / name)
    write_json(root / 'bundle/pipeline/observe.json', {'Observe': {'recognition': 'DirectHit', 'action': 'DoNothing'}})
    resource = Resource()
    wait(resource.post_bundle(root / 'bundle'))
    controller = OfflineController()
    wait(controller.post_connection())
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError('Offline SDK initialization failed')
    observer = Vision.__new__(Vision)
    observer.tasker = tasker
    captured = wait(controller.post_screencap()).get()
    match = observer.recognize('TemplateMatch', JTemplateMatch(
        template=['sdk-template.png'], threshold=[.99], roi=(250, 150, 150, 150)), captured)
    if not match.hit or match.raw_detail['best']['box'][:2] != [300, 200]:
        raise RuntimeError(f'Offline template recognition failed: {match.raw_detail}')
    observer.templates = {'offline_variants': ['sdk-template.png', 'sdk-template.png']}
    observer.template_rois = {'offline_variants': (250, 150, 150, 150)}
    variants = observer.match('offline_variants', captured)
    if variants is None or variants['box'][:2] != [300, 200]:
        raise RuntimeError('Offline multi-template recovery recognition failed')
    observer.settings = SimpleNamespace(data=root)
    observer.controller = controller
    check_uid_frames(observer)
    check_formation_frames(observer, frame, controls)
    observer.templates = {'battle': 'sdk-template.png'}
    frame[20:44, 1160:1192] = template
    with patch('maa_agent.artifacts.retention.retention_checkpoint'):
        shot = observer.capture_battle(root / 'battle.png')
    if shot.get('battle_hud') != {'source': 'battle_template'} or not Path(shot['path']).is_file():
        raise RuntimeError(f'Offline battle capture failed: {shot}')
    print(json.dumps({'sdk_version': Library.version(), 'capture_shape': list(captured.shape),
                      'template_box': match.raw_detail['best']['box'], 'recovery_variants_checked': True,
                      'formation_frames_checked': True, 'battle_hud_checked': True, 'doctor_frames_checked': True,
                      'uid_verification_checked': True, 'offline': True}))
    tasker.post_stop().wait()
    del observer, tasker, controller, resource


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        run(Path(sys.argv[2]))
        return
    cache = Path(__file__).resolve().parents[1] / '.runtime/sdk-checks'
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        root = Path(temp).resolve()
        if not root.is_relative_to(cache.resolve()):
            raise ValueError('SDK temporary directory must stay inside the project cache')
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', str(root)], check=True)


if __name__ == '__main__':
    main()
