from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import dotenv_values

from memory import TravelMemory


@pytest.mark.redis_integration
def test_redis_session_isolation_ttl_and_corrupt_history():
    config = dotenv_values(Path(__file__).resolve().parents[1] / "backend" / ".env")
    url = os.getenv("TRAVEL_TEST_REDIS_URL") or config.get("REDIS_URL")
    if not url:
        pytest.skip("Configure TRAVEL_TEST_REDIS_URL or backend/.env REDIS_URL")
    memory = TravelMemory(url, prefix=f"travel-test:{uuid4().hex}", ttl_seconds=60)
    key = memory._key("alice", "messages")
    try:
        memory.append_message("alice", "user", "Plan a trip")
        assert memory.get_messages("alice") == [{"role": "user", "content": "Plan a trip"}]
        assert memory.get_messages("bob") == []
        assert 0 < memory.client.ttl(key) <= 60
        memory.client.set(key, "{broken", ex=60)
        assert memory.get_messages("alice") == []

        prior = {"role": "assistant", "content": "Earlier reply from Z\u00fcrich"}
        memory.save_messages("alice", [prior])
        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(
                lambda i: memory.append_turn("alice", f"Question {i}", f"Reply {i}"),
                range(32),
            ))
        history = memory.get_messages("alice")
        assert history[0] == prior
        assert len(history) == 65
        assert {message["content"] for message in history[1::2]} == {
            f"Question {i}" for i in range(32)
        }
        for user, assistant in zip(history[1::2], history[2::2]):
            assert user["role"] == "user"
            assert assistant == {
                "role": "assistant", "content": user["content"].replace("Question", "Reply")
            }
    finally:
        try:
            memory.client.delete(key)
        finally:
            memory.client.close()
