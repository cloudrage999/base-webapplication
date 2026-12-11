package mmtp

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

type Role int

const (
	RoleSender   Role = iota // we SEND orders (data source); hub receives
	RoleReceiver             // we RECEIVE hub responses
)

func (r Role) String() string {
	if r == RoleSender {
		return "sender"
	}
	return "receiver"
}

// Config of one MMTP client session.
type Config struct {
	Addr     string
	Username string
	Password string
	Role     Role

	WindowSize    int           // sender: max unsynced messages (default 4000, min 10)
	StartWithNext bool          // receiver: ask for "START WITH NEXT MESSAGE!" instead of resuming
	DialTimeout   time.Duration // default 10s
	Heartbeat     time.Duration // send HEARTBEAT after this much outgoing silence (default 5s)
	AckTimer      time.Duration // sender: SYNC-REQ if nothing was acknowledged for this long (default 3s)
	IdleTimeout   time.Duration // close if the hub sends nothing at all for this long (0 = off)
	WriteTimeout  time.Duration // per write (default 30s)
	AllowFaults   bool          // permit ArmFault (test hubs only; hubd gates this twice)
	StartFault    string        // fault armed before the handshake (wrong_start_id)
}

// Callbacks are optional. They run on the session's read goroutine: keep them fast, and copy
// admin/app if you keep them (the slices alias a reused buffer).
type Callbacks struct {
	OnData    func(seq int64, admin, app []byte)
	OnReady   func(nextSeq int64)
	OnSyncAck func(lastSeq int64)
	OnClosed  func(err error)
	OnLog     func(level, msg string)
}

type Stats struct {
	Role              string  `json:"role"`
	Physical          bool    `json:"physical"`
	Logical           bool    `json:"logical"`
	Ready             bool    `json:"ready"`
	LastSeq           int64   `json:"last_seq"`
	LastSynced        int64   `json:"last_synced"`
	WindowRoom        int64   `json:"window_room"`
	Window            int     `json:"window"`
	Sent              int64   `json:"sent"`
	Received          int64   `json:"received"`
	SyncReqSent       int64   `json:"sync_req_sent"`
	SyncReqReceived   int64   `json:"sync_req_received"`
	SyncAckReceived   int64   `json:"sync_ack_received"`
	SyncRTTLastMs     float64 `json:"sync_rtt_last_ms"`
	SyncRTTMaxMs      float64 `json:"sync_rtt_max_ms"`
	SyncRTTAvgMs      float64 `json:"sync_rtt_avg_ms"`
	SyncRTTP50Ms      float64 `json:"sync_rtt_p50_ms"`
	SyncRTTP99Ms      float64 `json:"sync_rtt_p99_ms"`
	ErrIndReceived    int64   `json:"err_ind_received"`
	SeqGaps           int64   `json:"seq_gaps"`
	BytesWritten      int64   `json:"bytes_written"`
	BytesRead         int64   `json:"bytes_read"`
	LastActivityAgoMs int64   `json:"last_activity_ago_ms"`
}

var (
	ErrNotReady = errors.New("mmtp: session not ready")
	ErrClosed   = errors.New("mmtp: session closed")
	ErrNack     = errors.New("mmtp: connection refused by hub")
)

type Session struct {
	cfg Config
	cb  Callbacks

	conn net.Conn
	wmu  sync.Mutex // serialises writes so frames stay whole
	smu  sync.Mutex // serialises SendBatch: sequence numbers must hit the wire in order

	mu             sync.Mutex // protocol state below
	logical        bool
	startOK        bool
	waitCnxAck     bool
	waitDcnxAck    bool
	lastSeq        int64
	lastSynced     int64
	lastSyncReqSeq int64
	lastMsgID      string
	expectedStart  string
	syncInFlight   bool
	syncSentAt     time.Time
	ackTimer       *time.Timer

	physical atomic.Bool
	closed   atomic.Bool
	readyCh  chan struct{}
	readyOne sync.Once
	doneCh   chan struct{}
	windowCh chan struct{} // poked when the window re-opens
	dcnxCh   chan struct{}
	events   eventLog
	faults   faultState
	failMu   sync.Mutex
	failErr  error

	lastSendNs atomic.Int64
	lastReadNs atomic.Int64

	sent, received, syncReqSent, syncReqRecv, syncAckRecv atomic.Int64
	errInd, seqGaps, bytesW, bytesR                       atomic.Int64
	rttLastUs, rttMaxUs, rttSumUs, rttCount               atomic.Int64
	rttMu                                                 sync.Mutex
	rttSamples                                            [512]int64 // microseconds, ring
}

func New(cfg Config, cb Callbacks) *Session {
	if cfg.WindowSize <= 0 {
		cfg.WindowSize = 4000
	}
	if cfg.WindowSize < 10 {
		cfg.WindowSize = 10
	}
	if cfg.DialTimeout == 0 {
		cfg.DialTimeout = 10 * time.Second
	}
	if cfg.Heartbeat == 0 {
		cfg.Heartbeat = 5 * time.Second
	}
	if cfg.AckTimer == 0 {
		cfg.AckTimer = 3 * time.Second
	}
	if cfg.WriteTimeout == 0 {
		cfg.WriteTimeout = 30 * time.Second
	}
	return &Session{
		cfg: cfg, cb: cb,
		lastMsgID: PadRight("", MsgIDLen),
		readyCh:   make(chan struct{}),
		doneCh:    make(chan struct{}),
		windowCh:  make(chan struct{}, 1),
		dcnxCh:    make(chan struct{}, 1),
	}
}

func (s *Session) logf(level, f string, a ...any) {
	if s.cb.OnLog != nil {
		s.cb.OnLog(level, fmt.Sprintf(f, a...))
	}
}

// Connect dials, performs CONX-REQ/ACK and the START handshake, and returns once the session is
// ready (sender: may send DATA; receiver: the hub's feed is active) or on failure/timeout.
func (s *Session) Connect(ctx context.Context) error {
	d := net.Dialer{Timeout: s.cfg.DialTimeout}
	c, err := d.DialContext(ctx, "tcp", s.cfg.Addr)
	if err != nil {
		return fmt.Errorf("dial %s: %w", s.cfg.Addr, err)
	}
	if tc, ok := c.(*net.TCPConn); ok {
		tc.SetNoDelay(true)
	}
	s.conn = c
	s.emit("info", "tcp", "connected to "+s.cfg.Addr)
	if s.cfg.StartFault != "" {
		if err := s.ArmFault(s.cfg.StartFault, 0); err != nil {
			s.fail(err)
			return err
		}
	}
	s.physical.Store(true)
	s.touchSend()
	s.lastReadNs.Store(time.Now().UnixNano())
	go s.readLoop()
	go s.heartbeatLoop()

	s.mu.Lock()
	s.waitCnxAck = true
	s.mu.Unlock()
	s.emit("info", "conx_req", "login sent as "+s.cfg.Username)
	if err := s.send(TConnReq, ConnReqBody(s.cfg.Username, s.cfg.Password)); err != nil {
		s.fail(err)
		return err
	}
	select {
	case <-s.readyCh:
		return nil
	case <-s.doneCh:
		return s.err(ErrClosed)
	case <-ctx.Done():
		s.fail(ctx.Err())
		return ctx.Err()
	}
}

// Ready reports whether the START handshake is complete.
func (s *Session) Ready() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.startOK && s.logical && s.physical.Load()
}

func (s *Session) Done() <-chan struct{} { return s.doneCh }

// Err is the reason the session closed (nil while open / after a clean close).
func (s *Session) Err() error {
	s.failMu.Lock()
	defer s.failMu.Unlock()
	return s.failErr
}

func (s *Session) err(def error) error {
	if e := s.Err(); e != nil {
		return e
	}
	return def
}

// ---------------------------------------------------------------------------------------------
// Sending

func (s *Session) touchSend() { s.lastSendNs.Store(time.Now().UnixNano()) }

func (s *Session) writeRaw(b []byte) error {
	if !s.physical.Load() {
		return ErrClosed
	}
	s.wmu.Lock()
	defer s.wmu.Unlock()
	s.conn.SetWriteDeadline(time.Now().Add(s.cfg.WriteTimeout))
	n, err := s.conn.Write(b)
	s.bytesW.Add(int64(n))
	if err != nil {
		go s.fail(fmt.Errorf("write: %w", err))
		return err
	}
	s.touchSend()
	return nil
}

func (s *Session) send(typ int, body []byte) error {
	return s.writeRaw(Frame(make([]byte, 0, Overhead+len(body)), typ, body))
}

func (s *Session) sendError(typ, sub int, seq int64) {
	_ = s.send(TError, ErrorBody(typ, sub, seq, nil))
}

// Order is one DATA-MSG payload.
type Order struct {
	Admin []byte
	App   []byte
}

// SendBatch writes as many orders as the window allows in ONE write and returns how many were
// accepted (always a prefix). Like the Python sender it stops at the first order that would exceed
// last_synced + window; the rest must be retried after the window re-opens (see SendAll).
func (s *Session) SendBatch(orders []Order) (int, error) {
	if s.cfg.Role != RoleSender {
		return 0, errors.New("mmtp: not a sender")
	}
	for _, o := range orders {
		if len(o.Admin) > AdminMax || len(o.App) > AppMax {
			return 0, fmt.Errorf("mmtp: payload too large (admin %d, app %d)", len(o.Admin), len(o.App))
		}
	}
	s.smu.Lock()
	defer s.smu.Unlock()
	s.mu.Lock()
	if !(s.logical && s.startOK && s.physical.Load()) {
		s.mu.Unlock()
		return 0, ErrNotReady
	}
	room := s.lastSynced + int64(s.cfg.WindowSize) - s.lastSeq
	n := len(orders)
	if int64(n) > room {
		if room < 0 {
			room = 0
		}
		n = int(room)
	}
	if n == 0 {
		s.mu.Unlock()
		return 0, nil
	}
	var buf []byte
	var seq int64
	if s.faults.count.Load() > 0 {
		buf, seq = s.applyDataFaults(orders[:n], s.lastSeq)
	} else {
		size := 0
		for _, o := range orders[:n] {
			size += DataOverhead + len(o.Admin) + len(o.App)
		}
		buf = make([]byte, 0, size)
		seq = s.lastSeq
		for _, o := range orders[:n] {
			seq++
			buf = AppendData(buf, seq, o.Admin, o.App)
		}
	}
	s.lastSeq = seq
	s.mu.Unlock()

	if err := s.writeRaw(buf); err != nil {
		return 0, err
	}
	s.sent.Add(int64(n))
	s.afterSend()
	return n, nil
}

// SendAll sends every order, waiting for the window to re-open when it is full.
func (s *Session) SendAll(ctx context.Context, orders []Order) (int, error) {
	done := 0
	for done < len(orders) {
		n, err := s.SendBatch(orders[done:])
		done += n
		if err != nil {
			return done, err
		}
		if done == len(orders) {
			break
		}
		if n == 0 {
			// window full: make sure an ack is on its way, then wait
			s.syncRequest(false)
			select {
			case <-s.windowCh:
			case <-time.After(s.cfg.AckTimer):
			case <-s.doneCh:
				return done, s.err(ErrClosed)
			case <-ctx.Done():
				return done, ctx.Err()
			}
		}
	}
	return done, nil
}

// afterSend decides whether to ask for an acknowledgement: at half window (or later) when none is
// outstanding, else arm the 3 s safety timer (C++ ackRequestTimer).
func (s *Session) afterSend() {
	s.mu.Lock()
	need := s.lastSeq-s.lastSynced >= int64(s.cfg.WindowSize/2) && !s.syncInFlight
	if s.ackTimer == nil {
		s.ackTimer = time.AfterFunc(s.cfg.AckTimer, s.onAckTimer)
	} else {
		s.ackTimer.Reset(s.cfg.AckTimer)
	}
	s.mu.Unlock()
	if need {
		s.syncRequest(false)
	}
}

// onAckTimer is the safety timer. It re-asks for an acknowledgement and re-arms itself while messages remain
// unacknowledged: without the re-arm a lost SYNC-ACK stalled a full window until the next send (the timer only
// fired once and the old code refused to repeat a request for the same sequence number).
func (s *Session) onAckTimer() {
	s.syncRequest(true)
	s.mu.Lock()
	again := !s.closed.Load() && s.lastSeq > s.lastSynced && s.ackTimer != nil
	if again {
		s.ackTimer.Reset(s.cfg.AckTimer)
	}
	s.mu.Unlock()
}

// syncRequest sends SYNC-REQ unless one was already sent for the current last sequence number.
// timer=true is the stall-recovery path (allowed even if one is in flight).
func (s *Session) syncRequest(timer bool) {
	s.mu.Lock()
	if s.closed.Load() || !s.physical.Load() || s.cfg.Role != RoleSender {
		s.mu.Unlock()
		return
	}
	if !timer && (s.lastSyncReqSeq == s.lastSeq || s.syncInFlight) {
		s.mu.Unlock()
		return
	}
	// stall recovery: re-ask for the same sequence only when the previous request has waited a full timer
	if timer && s.lastSyncReqSeq == s.lastSeq && time.Since(s.syncSentAt) < s.cfg.AckTimer*9/10 {
		s.mu.Unlock()
		return
	}
	if s.lastSeq == s.lastSynced { // nothing unacknowledged
		s.mu.Unlock()
		return
	}
	s.syncSentAt = time.Now()
	s.syncInFlight = true
	s.lastSyncReqSeq = s.lastSeq
	s.mu.Unlock()
	s.syncReqSent.Add(1)
	_ = s.send(TSyncReq, nil)
}

// ---------------------------------------------------------------------------------------------
// Receiving

func (s *Session) readLoop() {
	br := bufio.NewReaderSize(s.conn, 64<<10)
	buf := make([]byte, 10000+Overhead)
	var hdr [HeaderLen]byte
	for {
		if s.cfg.IdleTimeout > 0 {
			s.conn.SetReadDeadline(time.Now().Add(s.cfg.IdleTimeout))
		}
		// resynchronise on STX (garbage before a frame is skipped, like the Python parser)
		skipped := 0
		for {
			b, err := br.ReadByte()
			if err != nil {
				s.fail(readErr(err))
				return
			}
			if b == STX {
				break
			}
			if skipped++; skipped > 1<<20 {
				s.fail(errors.New("no STX in 1 MiB of input"))
				return
			}
		}
		hdr[0] = STX
		if _, err := io.ReadFull(br, hdr[1:]); err != nil {
			s.fail(readErr(err))
			return
		}
		size, err := FrameSize(hdr[:])
		if err != nil || size > len(buf) {
			s.sendError(ErrFieldInvalid, 1, 0)
			s.fail(fmt.Errorf("bad frame size %q", hdr[1:5]))
			return
		}
		copy(buf, hdr[:])
		if _, err := io.ReadFull(br, buf[HeaderLen:size]); err != nil {
			s.fail(readErr(err))
			return
		}
		s.bytesR.Add(int64(size))
		s.lastReadNs.Store(time.Now().UnixNano())
		if buf[size-1] != ETX {
			s.sendError(ErrFieldInvalid, 1, 0)
			s.fail(fmt.Errorf("bad ETX 0x%02x", buf[size-1]))
			return
		}
		typ, err := FrameType(hdr[:])
		if err != nil {
			s.fail(errors.New("bad message type field"))
			return
		}
		if err := s.handle(typ, buf[:size]); err != nil {
			s.fail(err)
			return
		}
	}
}

func readErr(err error) error {
	if errors.Is(err, io.EOF) {
		return nil // peer closed: not an error worth reporting beyond "closed"
	}
	return err
}

func (s *Session) handle(typ int, f []byte) error {
	body := f[HeaderLen : len(f)-1]
	switch typ {
	case TData:
		return s.onData(f, body)
	case TSyncReq:
		return s.onSyncReq()
	case TSyncAck:
		return s.onSyncAck(f, body)
	case TConnAck:
		return s.onConnAck(f, body)
	case TConnNack:
		return s.onConnNack(body)
	case TStartReq:
		return s.onStartReq(f, body)
	case TStartAck:
		return s.onStartAck(f, body)
	case TStartNack:
		return s.onStartNack(f, body)
	case TDcnxReq:
		return s.onDcnxReq(f, body)
	case TDcnxAck:
		return s.onDcnxAck()
	case THeartbeat:
		return nil
	case TService:
		return s.onService(body)
	case TError:
		s.errInd.Add(1)
		s.logf("warn", "ERR-IND received: %q", body)
		s.noteErrInd(body)
		return nil
	default:
		s.logf("warn", "unhandled message type %d", typ)
		return nil
	}
}

func (s *Session) onConnAck(f, body []byte) error {
	s.mu.Lock()
	if !s.waitCnxAck {
		s.mu.Unlock()
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	if len(f) != OldCnxAckSize && len(f) != NewCnxAckSize {
		s.mu.Unlock()
		return fmt.Errorf("CONX-ACK invalid size %d", len(f))
	}
	s.waitCnxAck = false
	s.emit("info", "conx_ack", "login accepted by the hub")
	s.logical = true
	if s.cfg.Role == RoleSender {
		s.expectedStart = PadRight("", MsgIDLen)
	} else {
		s.expectedStart = PadRight("", MsgIDLen)
		if s.cfg.StartWithNext {
			s.expectedStart = StartWithNext
		}
	}
	exp := s.expectedStart
	s.mu.Unlock()
	// Both roles ask the hub to start the data flow (the hub may also send its own START-REQ to a sender).
	return s.send(TStartReq, StartReqBody(exp, s.cfg.StartWithNext && s.cfg.Role == RoleReceiver))
}

func (s *Session) onConnNack(body []byte) error {
	s.mu.Lock()
	if !s.waitCnxAck {
		s.mu.Unlock()
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	s.waitCnxAck = false
	s.mu.Unlock()
	reason := -1
	if len(body) >= 2 {
		if n, err := atoi64(body[:2]); err == nil {
			reason = int(n)
		}
	}
	r := Explain(KindConxNack, reason)
	s.note("error", "conx_nack", "login refused", r)
	return fmt.Errorf("%w (reason %d): %s. %s What to do: %s", ErrNack, reason, r.Name, r.Meaning, r.Hint)
}

func (s *Session) onStartReq(f, body []byte) error {
	if len(f) != StartReqSize {
		s.sendError(ErrFieldInvalid, 1, 0)
		return fmt.Errorf("START-REQ invalid size %d", len(f))
	}
	if s.cfg.Role != RoleSender {
		s.logf("warn", "START-REQ received by a receiver; ignored")
		return nil
	}
	msgID := string(body[:MsgIDLen])
	s.mu.Lock()
	if !s.logical {
		s.mu.Unlock()
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	// The hub (re)starts the flow: answer START-ACK with next sequence 1 (as the Python sender does).
	s.lastSeq, s.lastSynced, s.lastSyncReqSeq = 0, 0, 0
	s.startOK = true
	s.syncInFlight = false
	s.mu.Unlock()
	ackID := msgID
	if s.takeFault(FaultWrongStartID) {
		ackID = PadRight("X"+msgID, MsgIDLen)[:MsgIDLen]
		s.emit("fault", "fault", "fault wrong_start_id fired: START-ACK quotes a wrong message id")
	}
	if err := s.send(TStartAck, StartAckBody(1, ackID)); err != nil {
		return err
	}
	s.emit("info", "start", "hub started the flow (START-REQ answered)")
	s.markReady(1)
	s.pokeWindow()
	return nil
}

func (s *Session) onStartAck(f, body []byte) error {
	if len(f) != StartAckSize {
		s.sendError(ErrFieldInvalid, 1, 0)
		return fmt.Errorf("START-ACK invalid size %d", len(f))
	}
	next, err := atoi64(body[:SeqLen])
	if err != nil {
		return errors.New("START-ACK: invalid seq field")
	}
	msgID := string(body[SeqLen : SeqLen+MsgIDLen])
	s.mu.Lock()
	if s.expectedStart != "" && msgID != s.expectedStart {
		s.mu.Unlock()
		return fmt.Errorf("START-ACK msgID mismatch: got %q want %q", msgID, s.expectedStart)
	}
	if !s.logical || s.startOK {
		s.mu.Unlock()
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	s.lastSeq, s.lastSynced, s.lastSyncReqSeq = next-1, next-1, 0
	s.lastMsgID = msgID
	s.startOK = true
	s.mu.Unlock()
	s.emit("info", "start_ack", fmt.Sprintf("start accepted, next sequence %d", next))
	s.markReady(next)
	s.pokeWindow()
	return nil
}

func (s *Session) onStartNack(f, body []byte) error {
	if len(f) != StartNackSize {
		s.sendError(ErrFieldInvalid, 1, 0)
		return fmt.Errorf("START-NACK invalid size %d", len(f))
	}
	reason := -1
	if n, err := atoi64(body[:ReasonLen]); err == nil {
		reason = int(n)
	}
	r := Explain(KindStartNack, reason)
	s.note("error", "start_nack", "start refused", r)
	return fmt.Errorf("%w: START-NACK reason %d: %s. %s What to do: %s", ErrNack, reason, r.Name, r.Meaning, r.Hint)
}

func (s *Session) markReady(next int64) {
	s.readyOne.Do(func() {
		s.emit("info", "ready", fmt.Sprintf("session ready (%s)", s.cfg.Role))
		close(s.readyCh)
		if s.cb.OnReady != nil {
			s.cb.OnReady(next)
		}
	})
}

func (s *Session) onData(f, body []byte) error {
	s.mu.Lock()
	if !s.logical || s.cfg.Role != RoleReceiver || !s.startOK {
		s.mu.Unlock()
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	seq, admin, app, err := ParseDataBody(body)
	if err != nil {
		s.mu.Unlock()
		s.sendError(ErrFieldInvalid, 3, 0)
		return err
	}
	if seq != s.lastSeq+1 {
		last := s.lastMsgID
		exp := s.lastSeq + 1
		s.mu.Unlock()
		s.seqGaps.Add(1)
		s.logf("warn", "DATA-MSG seq mismatch: expected %d got %d -> START-REQ", exp, seq)
		return s.send(TStartReq, StartReqBody(last, false))
	}
	s.lastSeq = seq
	if len(admin) >= MsgIDLen+2 {
		s.lastMsgID = string(admin[2 : 2+MsgIDLen])
	} else {
		s.lastMsgID = PadRight("", MsgIDLen)
	}
	s.mu.Unlock()
	s.received.Add(1)
	if s.cb.OnData != nil {
		s.cb.OnData(seq, admin, app)
	}
	return nil
}

func (s *Session) onSyncReq() error {
	if s.cfg.Role != RoleReceiver {
		s.sendError(ErrOutOfContext, 0, 0)
		return errors.New("SYNC-REQ received by a sender")
	}
	s.syncReqRecv.Add(1)
	s.mu.Lock()
	body := SyncAckBody(s.lastSeq, s.lastMsgID)
	s.mu.Unlock()
	return s.send(TSyncAck, body)
}

func (s *Session) onSyncAck(f, body []byte) error {
	if len(f) != SyncAckSize {
		s.sendError(ErrFieldInvalid, 1, 0)
		return nil
	}
	got, err := atoi64(body[:SeqLen])
	if err != nil {
		s.sendError(ErrFieldInvalid, 3, 0)
		return nil
	}
	if s.takeFault(FaultDropSyncAck) {
		s.emit("fault", "fault", "fault drop_sync_ack fired: SYNC-ACK ignored")
		return nil
	}
	s.syncAckRecv.Add(1)
	s.mu.Lock()
	if !s.syncSentAt.IsZero() {
		us := time.Since(s.syncSentAt).Microseconds()
		s.syncSentAt = time.Time{}
		s.rttLastUs.Store(us)
		s.rttSumUs.Add(us)
		s.rttCount.Add(1)
		s.rttMu.Lock()
		s.rttSamples[int(s.rttCount.Load())%len(s.rttSamples)] = us
		s.rttMu.Unlock()
		if us > s.rttMaxUs.Load() {
			s.rttMaxUs.Store(us)
		}
	}
	s.syncInFlight = false
	if got > s.lastSynced { // never move backwards
		s.lastSynced = got
	}
	more := s.lastSeq-s.lastSynced >= int64(s.cfg.WindowSize/2)
	synced := s.lastSynced
	s.mu.Unlock()
	s.pokeWindow()
	if more {
		s.syncRequest(false)
	}
	if s.cb.OnSyncAck != nil {
		s.cb.OnSyncAck(synced)
	}
	return nil
}

func (s *Session) pokeWindow() {
	select {
	case s.windowCh <- struct{}{}:
	default:
	}
}

func (s *Session) onDcnxReq(f, body []byte) error {
	if len(f) != DcnxReqSize {
		s.sendError(ErrFieldInvalid, 1, 0)
		return fmt.Errorf("DCNX-REQ invalid size %d", len(f))
	}
	seq, err := atoi64(body[ReasonLen : ReasonLen+SeqLen])
	if err != nil {
		return errors.New("DCNX-REQ invalid fields")
	}
	if n, e := atoi64(body[:ReasonLen]); e == nil {
		s.note("warn", "dcnx", "hub requested disconnection", Explain(KindDcnx, int(n)))
	}
	_ = s.send(TDcnxAck, DcnxAckBody(seq))
	s.shutdown(nil)
	return nil
}

func (s *Session) onDcnxAck() error {
	s.mu.Lock()
	ok := s.waitDcnxAck
	s.waitDcnxAck = false
	s.mu.Unlock()
	if !ok {
		s.sendError(ErrOutOfContext, 0, 0)
		return nil
	}
	select {
	case s.dcnxCh <- struct{}{}:
	default:
	}
	return nil
}

func (s *Session) onService(body []byte) error {
	if len(body) < 8 {
		return nil
	}
	kind := trimSpace(string(body[:4]))
	n, err := atoi64(body[4:8])
	if err != nil {
		s.sendError(ErrFieldInvalid, 1, 0)
		return nil
	}
	end := 8 + int(n)
	if end > len(body) {
		end = len(body)
	}
	data := body[8:end]
	if kind == "PING" {
		return s.send(TService, ServiceBody("PONG", data))
	}
	return nil
}

// ---------------------------------------------------------------------------------------------
// Heartbeat, close

func (s *Session) heartbeatLoop() {
	iv := s.cfg.Heartbeat / 4
	if iv < 10*time.Millisecond {
		iv = 10 * time.Millisecond
	}
	t := time.NewTicker(iv)
	defer t.Stop()
	for {
		select {
		case <-s.doneCh:
			return
		case <-t.C:
			if time.Since(time.Unix(0, s.lastSendNs.Load())) >= s.cfg.Heartbeat && !s.heartbeatMuted() {
				_ = s.send(THeartbeat, nil)
			}
		}
	}
}

// Close performs a graceful DCNX-REQ (waiting briefly for DCNX-ACK) and closes the socket.
func (s *Session) Close() {
	s.mu.Lock()
	logical := s.logical && s.physical.Load()
	last := s.lastSeq
	if logical {
		s.waitDcnxAck = true
	}
	s.mu.Unlock()
	if logical {
		if err := s.send(TDcnxReq, DcnxReqBody(DcnxNormal, last)); err == nil {
			select {
			case <-s.dcnxCh:
			case <-s.doneCh:
			case <-time.After(3 * time.Second):
			}
		}
	}
	s.shutdown(nil)
}

// fail closes the session because of err (nil = peer closed normally).
func (s *Session) fail(err error) { s.shutdown(err) }

func (s *Session) shutdown(err error) {
	if !s.closed.CompareAndSwap(false, true) {
		return
	}
	s.failMu.Lock()
	s.failErr = err
	s.failMu.Unlock()
	if err != nil {
		s.emit("error", "closed", "session closed: "+err.Error())
	} else {
		s.emit("info", "closed", "session closed")
	}
	s.physical.Store(false)
	s.mu.Lock()
	if s.ackTimer != nil {
		s.ackTimer.Stop()
	}
	s.mu.Unlock()
	if s.conn != nil {
		s.conn.Close()
	}
	close(s.doneCh)
	if s.cb.OnClosed != nil {
		s.cb.OnClosed(err)
	}
}

// Snapshot returns the session counters.
func (s *Session) Snapshot() Stats {
	s.mu.Lock()
	st := Stats{
		Role: s.cfg.Role.String(), Logical: s.logical, Ready: s.startOK && s.logical && s.physical.Load(),
		LastSeq: s.lastSeq, LastSynced: s.lastSynced, Window: s.cfg.WindowSize,
		WindowRoom: s.lastSynced + int64(s.cfg.WindowSize) - s.lastSeq,
	}
	s.mu.Unlock()
	st.Physical = s.physical.Load()
	st.Sent, st.Received = s.sent.Load(), s.received.Load()
	st.SyncReqSent, st.SyncReqReceived, st.SyncAckReceived = s.syncReqSent.Load(), s.syncReqRecv.Load(), s.syncAckRecv.Load()
	st.SyncRTTLastMs = float64(s.rttLastUs.Load()) / 1000
	st.SyncRTTMaxMs = float64(s.rttMaxUs.Load()) / 1000
	if c := s.rttCount.Load(); c > 0 {
		st.SyncRTTAvgMs = float64(s.rttSumUs.Load()) / float64(c) / 1000
	}
	st.SyncRTTP50Ms, st.SyncRTTP99Ms = s.rttPercentiles()
	st.ErrIndReceived, st.SeqGaps = s.errInd.Load(), s.seqGaps.Load()
	st.BytesWritten, st.BytesRead = s.bytesW.Load(), s.bytesR.Load()
	st.LastActivityAgoMs = time.Since(time.Unix(0, s.lastReadNs.Load())).Milliseconds()
	return st
}

func (s *Session) rttPercentiles() (p50, p99 float64) {
	n := int(s.rttCount.Load())
	if n > len(s.rttSamples) {
		n = len(s.rttSamples)
	}
	if n == 0 {
		return 0, 0
	}
	s.rttMu.Lock()
	cp := make([]int64, 0, n)
	for i := 0; i < len(s.rttSamples); i++ {
		if s.rttSamples[i] > 0 {
			cp = append(cp, s.rttSamples[i])
		}
	}
	s.rttMu.Unlock()
	if len(cp) == 0 {
		return 0, 0
	}
	sort.Slice(cp, func(i, j int) bool { return cp[i] < cp[j] })
	at := func(q float64) float64 {
		i := int(float64(len(cp)-1) * q)
		return float64(cp[i]) / 1000
	}
	return at(0.5), at(0.99)
}

// noteErrInd records an ERR-IND the hub sent (body: type(2) sub(2) seq(8) refusedLen(4) refused).
func (s *Session) noteErrInd(body []byte) {
	if len(body) < 2 {
		s.emit("warn", "err_ind", "ERR-IND received (unreadable)")
		return
	}
	n, err := atoi64(body[:2])
	if err != nil {
		s.emit("warn", "err_ind", "ERR-IND received (unreadable type)")
		return
	}
	s.note("warn", "err_ind", "hub reported an error", Explain(KindErrInd, int(n)))
}
