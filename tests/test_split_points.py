import pathlib
import sys
import unittest

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from split_points import quiet_cut


class QuietCutTests(unittest.TestCase):
    def test_prefers_a_sustained_dip_over_a_sample_dropout(self):
        audio = np.ones(6000, dtype=np.float32)
        audio[3000] = 0
        audio[1750:2250] = 0.02
        self.assertTrue(1.9 <= quiet_cut(audio, 1000, 3, 30) <= 2.1)

    def test_flat_bed_or_distant_dip_keeps_requested_time(self):
        audio = np.ones(6000, dtype=np.float32)
        audio[:500] = 0
        self.assertEqual(quiet_cut(audio, 1000, 3, 30), 3)
        audio[2900:3450] = 0.8
        self.assertEqual(quiet_cut(audio, 1000, 3, 30), 3)
