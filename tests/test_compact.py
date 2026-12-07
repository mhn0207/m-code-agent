import unittest

from agent.compact import micro_compact


class MicroCompactionTests(unittest.TestCase):
    def test_keeps_the_full_latest_tool_result_batch(self):
        old = {"type": "tool_result", "tool_use_id": "old", "content": "old output " * 20}
        latest = [
            {"type": "tool_result", "tool_use_id": f"new-{index}", "content": f"new output {index} " * 20}
            for index in range(5)
        ]
        messages = [
            {"role": "user", "content": [old]},
            {"role": "user", "content": latest},
            {"role": "user", "content": [{"type": "text", "text": "A teammate finished a task."}]},
        ]

        compacted = micro_compact(messages)

        self.assertEqual(compacted[1:], messages[1:])
        self.assertEqual(compacted[0]["content"][0]["tool_use_id"], "old")
        self.assertNotEqual(compacted[0]["content"][0]["content"], old["content"])
        self.assertEqual(messages[0]["content"][0]["content"], "old output " * 20)
