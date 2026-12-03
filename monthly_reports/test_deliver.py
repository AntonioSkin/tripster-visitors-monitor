import copy
import unittest
from monthly_reports.deliver import deliver, validate


class DeliveryTests(unittest.TestCase):
    def test_two_messages_and_repeat_is_silent(self):
        state = {}
        sent = []
        def read():
            return copy.deepcopy(state.get("receipt")), state.get("sha")
        def write(receipt, sha):
            state["receipt"] = copy.deepcopy(receipt)
            state["sha"] = str(int(state.get("sha", "0")) + 1)
            return state["sha"]
        def send(text):
            sent.append(text)
            return {"ok": True, "result": {"message_id": len(sent)}}
        payload = {"id": "test", "messages": ["one", "two"]}
        deliver(payload, read, write, send)
        deliver(payload, read, write, send)
        self.assertEqual(sent, ["one", "two"])
        with self.assertRaises(ValueError):
            deliver(dict(payload, messages=["changed", "two"]), read, write, send)

    def test_unknown_send_is_not_repeated(self):
        state = {}
        calls = []
        def read():
            return copy.deepcopy(state.get("receipt")), "sha"
        def write(receipt, sha):
            state["receipt"] = copy.deepcopy(receipt)
            return "sha"
        def send(text):
            calls.append(text)
            raise TimeoutError()
        payload = {"id": "test", "messages": ["one", "two"]}
        with self.assertRaises(TimeoutError):
            deliver(payload, read, write, send)
        with self.assertRaises(RuntimeError):
            deliver(payload, read, write, send)
        self.assertEqual(calls, ["one"])

    def test_reject_invalid_request_before_sending(self):
        for payload in [{"id": "../x", "messages": ["one", "two"]},
                        {"id": "x", "messages": ["one"]},
                        {"id": "x", "messages": ["x" * 4001, "two"]}]:
            with self.assertRaises(ValueError):
                validate(payload)

