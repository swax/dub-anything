import pathlib
import sys
import unittest
from unittest.mock import patch

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import dub


class BackendGetTests(unittest.TestCase):
    def test_a_busy_backend_is_read_again(self):
        answers = [requests.exceptions.ReadTimeout("busy"), requests.exceptions.ConnectionError("reset"), "answer"]
        with (
            patch.object(dub.requests, "get", side_effect=answers) as get,
            patch.object(dub.time, "sleep") as sleep,
        ):
            self.assertEqual(dub.backend_get("/engines/tts", pause=2), "answer")
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args.args[0], f"{dub.API}/engines/tts")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])  # a growing wait

    def test_the_last_failure_is_raised(self):
        with (
            patch.object(dub.requests, "get", side_effect=requests.exceptions.ReadTimeout("down")) as get,
            patch.object(dub.time, "sleep"),
            self.assertRaises(requests.exceptions.ReadTimeout),
        ):
            dub.backend_get("/engines/tts", tries=3)
        self.assertEqual(get.call_count, 3)

    def test_an_answer_with_an_error_status_is_not_retried(self):
        class Refused:
            ok = False

        with patch.object(dub.requests, "get", return_value=Refused()) as get, patch.object(dub.time, "sleep") as sleep:
            self.assertFalse(dub.backend_get("/profiles/gone").ok)
        self.assertEqual(get.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
