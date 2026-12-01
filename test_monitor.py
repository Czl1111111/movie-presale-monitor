import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("monitor", Path(__file__).with_name("monitor.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
C = {"movie_id": 10, "movie_name": "Example Film", "cinema_id": 20,
     "cinema_name": "Example Cinema", "city_id": 30,
     "monitor_key": "0" * 32}


def sample():
    return {"success": True, "data": {"cinemaId": 20, "cinemaName": "Example Cinema",
        "sell": True, "movies": [{"id": 10, "nm": "ExampleFilm", "shows": [{"plist": [
            {"ticketStatus": 0, "enterShowSeat": 1, "forbiddenTip": "",
             "seqNo": "example", "dt": "2099-12-16", "tm": "19:00", "th": "Screen 1"}
        ]}]}]}}


# Production titles are normalized without spaces; keep the synthetic title aligned.
C["movie_name"] = "ExampleFilm"


class MonitorTests(unittest.TestCase):
    def test_target_and_purchase_filters(self):
        data = sample()
        self.assertEqual(len(m.available_shows(data, C)), 1)
        row = data["data"]["movies"][0]["shows"][0]["plist"][0]
        for status in (1, 2, 3):
            row["ticketStatus"] = status
            self.assertEqual(m.available_shows(data, C), [])
        row["ticketStatus"] = 5
        self.assertEqual(len(m.available_shows(data, C)), 1)
        row["enterShowSeat"] = 0
        self.assertEqual(m.available_shows(data, C), [])
        row["enterShowSeat"] = 1
        row["forbiddenTip"] = "Not available"
        self.assertEqual(m.available_shows(data, C), [])
        row["forbiddenTip"] = ""
        row["dt"] = "2020-01-01"
        self.assertEqual(m.available_shows(data, C), [])
        data["data"]["movies"][0]["id"] = 99
        self.assertEqual(m.available_shows(data, C), [])
        data["data"]["cinemaId"] = 99
        with self.assertRaises(m.MonitorError):
            m.available_shows(data, C)

    def test_bad_data_is_an_error(self):
        for payload in ([], {}, {"success": False}, {"success": True, "data": {}}):
            with self.assertRaises(m.MonitorError):
                m.available_shows(payload, C)
        data = sample()
        data["data"]["movies"][0]["shows"][0]["plist"][0]["ticketStatus"] = 99
        with self.assertRaises(m.MonitorError):
            m.available_shows(data, C)

    def test_detection_is_saved_before_email_and_survives_restart(self):
        saved = {}
        calls = []
        def save(c, state, sha):
            saved.clear()
            saved.update(copy.deepcopy(state))
            calls.append("save")
            return "version"
        def send(*args):
            calls.append("send")
            if calls.count("send") == 1:
                raise OSError("offline")
        with patch.object(m, "load_state", side_effect=lambda c: (copy.deepcopy(saved), "version")), \
             patch.object(m, "save_state", side_effect=save), \
             patch.object(m, "fetch", return_value=sample()) as fetch, \
             patch.object(m, "send_email", side_effect=send) as mail, \
             patch.object(m, "disable") as disable:
            with self.assertRaises(OSError):
                m.run(C, "run")
            self.assertEqual(calls, ["save", "send"])
            self.assertNotIn("notified_at", saved)
            m.run(C, "run")
            self.assertIn("notified_at", saved)
            m.run(C, "run")
            self.assertEqual(mail.call_count, 2)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(disable.call_count, 2)

    def test_state_write_failure_prevents_email(self):
        with patch.object(m, "load_state", return_value=({}, None)), \
             patch.object(m, "fetch", return_value=sample()), \
             patch.object(m, "save_state", side_effect=OSError("storage offline")), \
             patch.object(m, "send_email") as mail:
            with self.assertRaises(OSError):
                m.run(C, "run")
            mail.assert_not_called()

    def test_waiting_does_not_write_state_or_email(self):
        data = sample()
        data["data"]["movies"] = []
        with patch.object(m, "load_state", return_value=({}, None)), \
             patch.object(m, "fetch", return_value=data), \
             patch.object(m, "save_state") as save, patch.object(m, "send_email") as mail:
            m.run(C, "run")
            save.assert_not_called()
            mail.assert_not_called()

    def test_source_error_never_sends_test_email(self):
        with patch.object(m, "fetch", return_value={"success": False}), \
             patch.object(m, "send_email") as mail:
            with self.assertRaises(m.MonitorError):
                m.run(C, "test")
            mail.assert_not_called()

    def test_public_state_rejects_private_fields(self):
        with patch.object(m, "github") as api:
            with self.assertRaises(m.MonitorError):
                m.save_state(C, {"recipient": "private@example.invalid"}, None)
            api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
