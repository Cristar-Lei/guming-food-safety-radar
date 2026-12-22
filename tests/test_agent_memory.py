from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import agent_memory


class AgentMemoryTest(unittest.TestCase):
    def test_reads_region_scoped_recent_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_memory.append(tmp, {"region": "杭州西湖区", "summary": "one"})
            agent_memory.append(tmp, {"region": "杭州拱墅区", "summary": "two"})
            agent_memory.append(tmp, {"region": "杭州西湖区", "summary": "three"})

            records = agent_memory.read_recent(tmp, "杭州西湖区", limit=5)

        self.assertEqual([item["summary"] for item in records], ["one", "three"])
        self.assertTrue(records[0]["recorded_at"])

    def test_retention_keeps_latest_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(5):
                agent_memory.append(tmp, {"region": "杭州西湖区", "index": index}, retention=2)
            records = agent_memory.read_recent(tmp, "杭州西湖区", limit=10)

        self.assertEqual([item["index"] for item in records], [3, 4])

    def test_invalid_lines_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent_events.jsonl"
            path.write_text('not-json\n{"region":"杭州西湖区","index":1}\n', encoding="utf-8")
            records = agent_memory.read_recent(tmp, "杭州西湖区")

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["index"], 1)


if __name__ == "__main__":
    unittest.main()
