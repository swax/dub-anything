"""Read both subtitle styles with one OCR call, keeping their provenance."""

import contextlib
import pathlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.subtitles import captions


class AutomaticTextTests(unittest.TestCase):
    def test_no_text_needs_only_one_ocr_call(self):
        ocr = Mock(return_value=types.SimpleNamespace(boxes=None))
        self.assertEqual(captions.read_auto_frame(ocr, np.zeros((100, 100, 3), dtype=np.uint8)), ([], []))
        ocr.assert_called_once()

    def test_subtitle_filter_uses_only_the_bottom_and_excludes_closed_captions(self):
        top = [[0, 10], [10, 10], [10, 20], [0, 20]]
        bottom = [[0, 80], [10, 80], [10, 90], [0, 90]]
        closed = [[20, 80], [30, 80], [30, 90], [20, 90]]
        result = types.SimpleNamespace(
            boxes=[top, bottom, closed], txts=["sign", "subtitle", "caption"], scores=[0.99, 0.99, 0.99]
        )
        with patch.object(captions, "caption_box", side_effect=lambda img, box: (box is closed, "white")):
            with patch.object(captions, "subtitle_text", return_value=(True, "white")):
                cc, subtitles = captions.read_auto_frame(lambda img: result, np.zeros((100, 100, 3), dtype=np.uint8))
        self.assertEqual([row[0] for row in cc], ["caption"])
        self.assertEqual([row[0] for row in subtitles], ["subtitle"])

    def test_same_text_detected_in_both_styles_is_not_duplicated(self):
        row = ("Hello there", "white", 10, 450, 100, 480)
        readings = [(0, [row]), (0.25, [row]), (0.5, [])]
        events = captions.automatic_events(readings, readings, 0.25)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "closed_caption")

    def test_outlined_subtitle_candidates_remain_distinct_evidence(self):
        row = ("A translated phrase", "white", 10, 450, 100, 480)
        readings = [(0, [row]), (0.25, [row]), (0.5, [])]
        events = captions.automatic_events([], readings, 0.25)
        self.assertEqual(events[0]["kind"], "subtitle")


class EngineTests(unittest.TestCase):
    def engine(self, lang, providers=("CPUExecutionProvider",), **options):
        """The reader for one language, the params it was built with, and what happened while it loaded."""
        events, built = [], {}

        @contextlib.contextmanager
        def lock(path):
            events.append("lock")
            yield
            events.append("unlock")

        class Reader:
            def __init__(self, params):
                events.append("reader")
                built.update(params)
                self.use_det = self.use_cls = self.use_rec = True

            def __call__(self, img, use_det=None, use_cls=None, use_rec=None):
                # Like RapidOCR, a call's switches stay set for the calls after it.
                self.use_det = self.use_det if use_det is None else use_det
                self.use_cls = self.use_cls if use_cls is None else use_cls
                self.use_rec = self.use_rec if use_rec is None else use_rec
                events.append((self.use_det, self.use_cls, self.use_rec))

        onnx = types.SimpleNamespace(
            set_default_logger_severity=Mock(),
            preload_dlls=Mock(),
            get_available_providers=lambda: list(providers),
        )
        enum = type("Enum", (dict,), {"MOBILE": "mobile", "__missing__": lambda self, key: key})()
        rapid = types.SimpleNamespace(LangRec=enum, ModelType=enum, OCRVersion=enum, RapidOCR=Reader)
        with (
            patch.dict(sys.modules, {"onnxruntime": onnx, "rapidocr": rapid}),
            patch.object(captions, "exclusive_lock", lock),
            patch.object(captions, "hold_gpu", side_effect=lambda: events.append("gpu")),
        ):
            reader, cuda = captions.engine(lang, **options)
        return reader, cuda, built, events

    def test_models_are_fetched_and_loaded_under_one_lock(self):
        reader, cuda, _, events = self.engine("ja")
        reader(None)
        self.assertFalse(cuda)
        self.assertEqual(
            events, ["lock", "reader", (True, False, False), (False, False, True), "unlock", (True, True, True)]
        )

    def test_the_detector_comes_from_the_recognisers_release(self):
        models = "Det.ocr_version", "Det.model_type", "Rec.ocr_version", "Rec.lang_type", "Rec.model_type"
        for lang, expected in (
            ("ja", ("PPOCRV6", "SMALL", "PPOCRV6", "CH", "SMALL")),
            ("ko", ("PPOCRV5", "mobile", "PPOCRV5", "KOREAN", "MOBILE")),
        ):
            built = self.engine(lang)[2]
            self.assertEqual(tuple(built[k] for k in models), expected)

    def test_a_reader_without_the_gpu_leaves_it_to_the_renders(self):
        providers = ("CUDAExecutionProvider", "CPUExecutionProvider")
        threads = "EngineConfig.onnxruntime.intra_op_num_threads"
        _, cuda, built, events = self.engine("ja", providers)
        self.assertTrue(cuda)
        self.assertEqual(events[0], "gpu")
        self.assertNotIn(threads, built)
        _, cuda, built, events = self.engine("ja", providers, gpu=False)
        self.assertFalse(cuda)
        self.assertNotIn("gpu", events)
        self.assertEqual(built[threads], 1)  # its caller reads several frames at once


if __name__ == "__main__":
    unittest.main()
