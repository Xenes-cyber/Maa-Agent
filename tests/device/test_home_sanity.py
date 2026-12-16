import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.device.recognition.sanity import home_sanity_roi
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision


def word(text, box, score=.99, **extra):
    return {'text': text, 'box': box, 'score': score, **extra}


HOME = [word('公开招募', [900, 450, 170, 40]), word('干员寻访', [1100, 450, 170, 40]),
        word('仓库', [1100, 590, 170, 40])]
# Public UI-only measurements from the reported frame; account fields are excluded.
OBSERVED = [word('031', [708, 128, 181, 93], .814511),
            word('理智/210', [778, 230, 103, 33], .999808),
            word('H', [714, 155, 61, 59], .270064),
            word('731', [748, 132, 141, 86], .92102),
            word('理智/210', [779, 228, 102, 36], .999912)]


class HomeSanityTests(unittest.TestCase):
    def numeric(self, value):
        return word(str(value), [807, 144, 64, 64], source='home_sanity_value_ocr')

    def test_caption_anchored_crop_excludes_the_reported_lightning_diamond(self):
        x, y, width, height = home_sanity_roi(OBSERVED)
        self.assertGreater(x, 805)
        self.assertLessEqual(x + width, 889)
        self.assertLessEqual(y, 144)
        self.assertGreaterEqual(y + height, 208)

    def test_reported_ocr_rounds_resolve_to_the_confirmed_numeric_value(self):
        result = interpret(HOME + OBSERVED + [self.numeric(31)], {'home_sanity_checked': True})
        self.assertEqual(result['sanity'], 31)
        self.assertEqual(result['sanity_capacity'], 210)
        self.assertEqual(result['sanity_source'], 'home_numeric_region')

    def test_conflicting_full_frame_values_stay_unknown_until_confirmation(self):
        result = interpret(HOME + OBSERVED)
        self.assertIsNone(result['sanity'])
        self.assertEqual(result['sanity_capacity'], 210)

    def test_confirmed_overflow_remains_above_capacity(self):
        raw = [word('731', [748, 132, 141, 86]), word('理智/210', [778, 230, 103, 33])]
        result = interpret(HOME + raw + [self.numeric(731)], {'home_sanity_checked': True})
        self.assertEqual(result['sanity'], 731)
        self.assertEqual(result['sanity_capacity'], 210)

    def test_cropped_suffix_alone_never_rewrites_a_possible_overflow(self):
        raw = [word('731', [748, 132, 141, 86]), word('理智/210', [778, 230, 103, 33])]
        result = interpret(HOME + raw + [self.numeric(31)], {'home_sanity_checked': True})
        self.assertIsNone(result['sanity'])

    def test_region_can_fill_a_value_missing_from_the_full_frame(self):
        result = interpret(HOME + [word('理智/210', [778, 230, 103, 33]), self.numeric(31)],
                           {'home_sanity_checked': True})
        self.assertEqual(result['sanity'], 31)

    def test_unconfirmed_large_prefix_stays_unknown(self):
        result = interpret(HOME + [word('731', [748, 132, 141, 86]), word('理智/210', [778, 230, 103, 33])])
        self.assertIsNone(result['sanity'])

    def test_zero_sanity_is_a_valid_confirmed_value(self):
        raw = [word('0', [805, 144, 66, 64]), word('理智/210', [778, 230, 103, 33])]
        result = interpret(HOME + raw + [self.numeric(0)], {'home_sanity_checked': True})
        self.assertEqual(result['sanity'], 0)

    def test_stage_page_overflow_keeps_its_existing_contract(self):
        result = interpret([word('地图', [1000, 300, 100, 30]),
                            word('开始行动', [1050, 630, 200, 40]), word('731/210', [1000, 20, 180, 30])])
        self.assertEqual(result['state'], 'stage_ready')
        self.assertEqual(result['sanity'], 731)

    def test_observe_uses_numeric_confirmation_on_the_same_frame(self):
        class Frame:
            shape = (720, 1280, 3)
            def copy(self):
                return Frame()
            def __setitem__(self, key, value):
                if self is frame:
                    raise AssertionError('Mask the evidence copy only')
                self.mask = (key, value)
            def __getitem__(self, key):
                return self
        class Picture:
            def save(self, path):
                Path(path).write_bytes(b'frame-fixture')
        frame = Frame()
        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Mock(return_value=frame))
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': HOME + OBSERVED}))
        vision.read_words = Mock(return_value=[self.numeric(31)])
        modules = {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw),
                   'PIL': SimpleNamespace(Image=SimpleNamespace(fromarray=lambda image: Picture()))}
        with tempfile.TemporaryDirectory() as temp, patch.dict('sys.modules', modules), \
             patch('maa_agent.artifacts.retention.retention_checkpoint'):
            vision.settings = SimpleNamespace(data=Path(temp))
            result = vision.observe(evidence_dir=Path(temp), name='home')
        self.assertEqual(result['sanity'], 31)
        vision.read_words.assert_called_once_with(home_sanity_roi(OBSERVED), contrast=False, image=frame)
        vision.controller.post_screencap.assert_called_once()
