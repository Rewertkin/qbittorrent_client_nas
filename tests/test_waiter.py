from unittest.mock import MagicMock

from src.torrent.waiter import MetadataWaiter, WaitRequest
from tests.conftest import FakeClock, HASH, MAGNET


def make_waiter(check_files):
    clock = FakeClock()
    submitted = []
    on_ready, on_timeout = MagicMock(), MagicMock()
    waiter = MetadataWaiter(check_files=check_files, submit=lambda fn, *args: submitted.append((fn, args)),
                            on_ready=on_ready, on_timeout=on_timeout, clock=clock)
    return waiter, clock, submitted, on_ready, on_timeout


def request(waiter, info_hash=HASH, minutes=60, interval=60):
    return WaitRequest(info_hash=info_hash, magnet=MAGNET, message_text="t", chat_id=1, message_id=2,
                       deadline=waiter.deadline_after(minutes), owned=True, check_interval=interval)


def test_keeps_waiting_until_files_appear():
    files = {"value": None}
    waiter, clock, submitted, on_ready, _ = make_waiter(lambda h: files["value"])
    req = request(waiter)
    waiter.add(req)
    for minute in range(1, 60):
        clock.now = minute * 60
        waiter.tick()
    assert submitted == [] and waiter.is_waiting(HASH)

    files["value"] = [{"name": "a.mkv"}]
    clock.now += 60
    waiter.tick()
    assert submitted == [(on_ready, (req, [{"name": "a.mkv"}]))]
    assert not waiter.is_waiting(HASH)


def test_timeout_after_deadline():
    waiter, clock, submitted, _, on_timeout = make_waiter(lambda h: None)
    req = request(waiter)
    waiter.add(req)
    clock.now = 60 * 60
    waiter.tick()
    assert submitted == [(on_timeout, (req,))]
    assert not waiter.is_waiting(HASH)


def test_many_torrents_independently():
    waiter, clock, submitted, on_ready, on_timeout = make_waiter(
        lambda h: [{"name": "x"}] if h == "a" * 40 else None)
    ready_req, late_req, still_req = request(waiter, "a" * 40), request(waiter, "b" * 40, minutes=1), \
        request(waiter, "c" * 40)
    for r in (ready_req, late_req, still_req):
        waiter.add(r)
    clock.now = 60
    waiter.tick()
    assert (on_ready, (ready_req, [{"name": "x"}])) in submitted
    assert (on_timeout, (late_req,)) in submitted
    assert waiter.is_waiting("c" * 40) and len(waiter) == 1


def test_check_interval_respected():
    check = MagicMock(return_value=None)
    waiter, clock, *_ = make_waiter(check)
    waiter.add(request(waiter, interval=2))
    for second in range(0, 11):
        clock.now = second
        waiter.tick()
    assert check.call_count == 6  # 0, 2, 4, 6, 8, 10


def test_survives_qb_errors():
    def broken(h):
        raise ConnectionError("нет связи")
    waiter, clock, submitted, *_ = make_waiter(broken)
    waiter.add(request(waiter))
    waiter.tick()
    assert submitted == [] and waiter.is_waiting(HASH)


def test_rejects_duplicate():
    waiter, *_ = make_waiter(lambda h: None)
    assert waiter.add(request(waiter))
    assert not waiter.add(request(waiter))
