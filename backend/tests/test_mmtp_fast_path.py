"""Differential test: MMTPSession's synchronous DATA-MSG fast path must behave
exactly like the original async handler for valid AND malformed frames --
same callbacks, same state, same error reports, same disconnects."""
import os, sys, asyncio, random
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from mmtp_service import mmtp_session as MS

def make_session():
    s = MS.MMTPSession()
    s.is_physically_connected = True
    s.is_logically_connected = True
    s.start_request_ok = True
    s.session_config.data_side = MS.SessionDataSide.RECEIVER
    s.events = []
    s.callbacks['data_msg_received'] = lambda a, p, m, t: s.events.append(("cb", bytes(a), bytes(p), bytes(m), t))
    async def _err(kind, a=0, b=0): s.events.append(("error", kind, a, b))
    async def _disc(*a, **k): s.events.append(("disconnect",)); s.is_physically_connected = False
    async def _sr(msgid): s.events.append(("start_request", msgid))
    s._send_error = _err
    s.disconnect_physical_connection = _disc
    s.send_start_request = _sr
    return s

def frame(seqn, admin=b"M0" + b"%-24d" % 7 + b" " * 102, app=b"0" * 16 + b"0172" + b"x" * 50, **over):
    fields = dict(seq=b"%08d" % seqn, al=b"%04d" % len(admin), pl=b"%04d" % len(app), admin=admin, app=app)
    fields.update(over)
    body = fields["seq"] + fields["al"] + fields["pl"] + fields["admin"] + fields["app"]
    return b"\x02" + b"%04d" % (8 + len(body)) + b"23" + body + fields.get("etx", b"\x03")

def run_stream(fast: bool, frames, setup=None):
    MS._FAST_DATA_PATH = fast
    s = make_session()
    if setup: setup(s)
    async def go():
        # one read() of ~20 frames at a time, like a real socket (the session
        # resets its buffer above 2x READ_BUFFER_SIZE in a single read)
        for i in range(0, len(frames), 20):
            s._input_buffer += b"".join(frames[i:i + 20])
            await s._process_buffer()
    asyncio.run(go())
    return s.events, s.last_sequence_number, s.last_msg_id, bytes(s._input_buffer), s.is_physically_connected

def same(frames, setup=None):
    a = run_stream(False, frames, setup); b = run_stream(True, frames, setup)
    assert a == b, (a, b)
    return a

def test_valid_stream_identical():
    ev, last, _, rest, _ = same([frame(i) for i in range(1, 200)])
    assert last == 199 and sum(1 for e in ev if e[0] == "cb") == 199

def test_short_and_missing_admin_identical():
    same([frame(1, admin=b""), frame(2, admin=b"M0" + b"A" * 10), frame(3, admin=b"M0" + b"B" * 24)])

def test_sequence_gap_identical():
    same([frame(1), frame(2), frame(9), frame(10)])

def test_wrong_lengths_and_bad_fields_identical():
    same([frame(1), frame(2, al=b"0999")])
    same([frame(1), frame(2, pl=b"9999")])
    same([frame(1), frame(2, pl=b"0003")])                 # declared app_len != real
    same([frame(1), frame(2, seq=b"ABCDEFGH")])
    same([frame(1), frame(2, al=b"12\xff4")])
    same([frame(1), frame(2, seq=b" 000002")])             # int() leniency must match too
    same([frame(1), frame(2, seq=b"-0000002")])

def test_out_of_context_identical():
    same([frame(1), frame(2)], setup=lambda s: setattr(s, "is_logically_connected", False))
    same([frame(1), frame(2)], setup=lambda s: setattr(s, "start_request_ok", False))
    same([frame(1), frame(2)], setup=lambda s: setattr(s.session_config, "data_side", MS.SessionDataSide.SENDER))

def test_callback_exception_identical():
    def boom(s):
        def cb(*a): s.events.append(("cb-raise",)); raise RuntimeError("x")
        s.callbacks['data_msg_received'] = cb
    same([frame(1), frame(2), frame(3)], setup=boom)

def test_partial_frame_left_in_buffer_identical():
    f = frame(3)
    same([frame(1), frame(2), f[:20]])

def test_random_fuzz_identical():
    rnd = random.Random(1234)
    for _ in range(300):
        frames = []
        seq = 1
        for _ in range(rnd.randint(1, 6)):
            kind = rnd.random()
            admin = bytes(rnd.choice(b"M0 abc123") for _ in range(rnd.choice([0, 5, 26, 128, 128, 128])))
            app = bytes(rnd.choice(b"0123456789 xy") for _ in range(rnd.choice([0, 3, 20, 227])))
            if kind < 0.7:
                frames.append(frame(seq, admin=admin, app=app)); seq += 1
            elif kind < 0.8:
                frames.append(frame(seq + rnd.randint(1, 5), admin=admin, app=app))
            elif kind < 0.9:
                f = bytearray(frame(seq, admin=admin, app=app)); i = rnd.randrange(7, len(f) - 1); f[i] = rnd.choice(b"9xZ \xff"); frames.append(bytes(f))
            else:
                frames.append(frame(seq, admin=admin, app=app, etx=b"\x04"))
        same(frames)
