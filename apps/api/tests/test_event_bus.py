from __future__ import annotations

from datetime import datetime, timedelta

from app.event_bus import InMemoryRedisStream, RedisEventBus


def test_event_bus_publish_and_replay() -> None:
    fake = InMemoryRedisStream()
    bus = RedisEventBus(redis_client=fake, stream_key="events", maxlen=10, approximate_trim=False)
    created_at = datetime.utcnow() - timedelta(seconds=5)

    first = bus.publish("alpha", {"value": 1}, event_id="10-0", created_at=created_at)
    second = bus.publish("beta", {"value": 2})

    assert first.id == "10-0"
    assert first.created_at == created_at
    assert second.event_type == "beta"

    replay = bus.since("10-0")
    assert [event.event_type for event in replay] == ["beta"]

    streamed = bus.read_blocking("0-0")
    assert [event.event_type for event in streamed] == ["alpha", "beta"]
