// Package hubsim is a small in-process MMTP hub used by the tests (and by hubd's own integration test).
// It speaks the HUB side of the protocol for both kinds of sessions:
//
//	ModeConsume: the client is a SENDER of orders; the hub checks sequence numbers, answers SYNC-REQ.
//	ModeFeed:    the client is a RECEIVER; the test pushes DATA-MSGs with Push().
package hubsim

import (
	"bufio"
	"fmt"
	"io"
	"net"
	"sync"
	"time"

	"marketsim/hubd/mmtp"
)

type Mode int

const (
	ModeConsume Mode = iota
	ModeFeed
)

type Msg struct {
	Seq   int64
	Admin []byte
	App   []byte
}

type Hub struct {
	Mode        Mode
	AckLatency  time.Duration // delay before SYNC-ACK
	NewCnxAck   bool          // answer with the 124-byte CONX-ACK
	HubStartReq bool          // hub initiates START-REQ (mockhub style) instead of waiting
	RejectConn  bool          // answer CONX-NACK
	DropAcks    bool          // never answer SYNC-REQ (stall)
	NackReason  int           // reason of the CONX-NACK when RejectConn (default 3)
	ReplyErrors bool          // answer sequence gaps/duplicates with ERR-IND 1/2 like a real hub

	ln   net.Listener
	mu   sync.Mutex
	conn net.Conn
	wmu  sync.Mutex

	Received        []Msg
	SeqErrors       int
	SyncReqs        int
	Heartbeats      int
	MaxOutstanding  int64
	Pongs           int
	Dcnx            bool
	StartReqs       int
	Errors          int // ERR-IND frames received from the client
	lastAcked       int64
	nextPush        int64
	ClientSyncAcks  int
	LastSyncAck     int64
	InvalidStartAck int // START-ACKs that quoted the wrong message id
	BadFrames       int // frames with a wrong end byte
}

func Start(mode Mode) *Hub { return StartOn(mode, "127.0.0.1:0") }

// Connected reports whether a client completed the START handshake.
func (h *Hub) Connected() bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.conn != nil && h.StartReqs > 0
}

func StartOn(mode Mode, addr string) *Hub {
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		panic(err)
	}
	h := &Hub{Mode: mode, ln: ln, nextPush: 1}
	go h.accept()
	return h
}

func (h *Hub) Addr() string { return h.ln.Addr().String() }
func (h *Hub) Close() {
	h.ln.Close()
	h.mu.Lock()
	if h.conn != nil {
		h.conn.Close()
	}
	h.mu.Unlock()
}

func (h *Hub) Count() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.Received)
}

func (h *Hub) accept() {
	for {
		c, err := h.ln.Accept()
		if err != nil {
			return
		}
		h.mu.Lock()
		h.conn = c
		h.mu.Unlock()
		go h.serve(c)
	}
}

func (h *Hub) write(typ int, body []byte) {
	h.wmu.Lock()
	defer h.wmu.Unlock()
	h.mu.Lock()
	c := h.conn
	h.mu.Unlock()
	if c != nil {
		c.Write(mmtp.Frame(nil, typ, body))
	}
}

// WriteRaw sends arbitrary bytes (to test the client's parser: fragmentation, garbage, bad frames).
func (h *Hub) WriteRaw(b []byte, chunk int, gap time.Duration) {
	h.wmu.Lock()
	defer h.wmu.Unlock()
	h.mu.Lock()
	c := h.conn
	h.mu.Unlock()
	for len(b) > 0 {
		n := chunk
		if n <= 0 || n > len(b) {
			n = len(b)
		}
		c.Write(b[:n])
		b = b[n:]
		if gap > 0 {
			time.Sleep(gap)
		}
	}
}

// Push sends the next DATA-MSG of the feed (ModeFeed). msgID goes into admin[2:26].
func (h *Hub) Push(msgID string, app []byte) int64 {
	h.mu.Lock()
	seq := h.nextPush
	h.nextPush++
	h.mu.Unlock()
	h.PushSeq(seq, msgID, app)
	return seq
}

// PushSeq sends a DATA-MSG with an explicit (possibly wrong) sequence number.
func (h *Hub) PushSeq(seq int64, msgID string, app []byte) {
	admin := make([]byte, 128)
	for i := range admin {
		admin[i] = ' '
	}
	copy(admin, "M0")
	copy(admin[2:26], mmtp.PadRight(msgID, 24))
	h.wmu.Lock()
	defer h.wmu.Unlock()
	h.mu.Lock()
	c := h.conn
	h.mu.Unlock()
	c.Write(mmtp.AppendData(nil, seq, admin, app))
}

func (h *Hub) RequestSync() { h.write(mmtp.TSyncReq, nil) }
func (h *Hub) Ping(data string) {
	h.write(mmtp.TService, mmtp.ServiceBody("PING", []byte(data)))
}
func (h *Hub) SendDcnx() { h.write(mmtp.TDcnxReq, mmtp.DcnxReqBody(1, 0)) }

func (h *Hub) serve(c net.Conn) {
	defer c.Close()
	r := bufio.NewReaderSize(c, 1<<20)
	hdr := make([]byte, mmtp.HeaderLen)
	for {
		if _, err := io.ReadFull(r, hdr); err != nil {
			return
		}
		size, err := mmtp.FrameSize(hdr)
		if err != nil {
			return
		}
		typ, _ := mmtp.FrameType(hdr)
		rest := make([]byte, size-mmtp.HeaderLen)
		if _, err := io.ReadFull(r, rest); err != nil {
			return
		}
		if rest[len(rest)-1] != mmtp.ETX {
			h.mu.Lock()
			h.BadFrames++
			h.mu.Unlock()
			h.write(mmtp.TError, mmtp.ErrorBody(5, 0, 0, nil))
			continue
		}
		body := rest[:len(rest)-1]
		h.onFrame(typ, size, body)
	}
}

func (h *Hub) onFrame(typ, size int, body []byte) {
	switch typ {
	case mmtp.TConnReq:
		if size != 47 {
			h.write(mmtp.TError, mmtp.ErrorBody(3, 1, 0, nil))
			return
		}
		if h.RejectConn {
			reason := h.NackReason
			if reason == 0 {
				reason = 3
			}
			h.write(mmtp.TConnNack, []byte(fmt.Sprintf("%02d", reason)))
			return
		}
		opts := string(body[15:31])
		if h.NewCnxAck {
			// total frame size 124 (the size the Python client accepts): options(16) + 100 bytes of hub info
			h.write(mmtp.TConnAck, append([]byte(opts), mmtp.PadRight("hub-info", 100)...))
		} else {
			h.write(mmtp.TConnAck, []byte(opts))
		}
		if h.HubStartReq {
			h.write(mmtp.TStartReq, []byte(mmtp.PadRight("", 24)))
		}
	case mmtp.TStartReq:
		h.mu.Lock()
		h.StartReqs++
		h.mu.Unlock()
		if h.HubStartReq {
			return // hub drives the start itself
		}
		id := string(body[:24])
		next := int64(1)
		h.write(mmtp.TStartAck, mmtp.StartAckBody(next, id))
		h.mu.Lock()
		h.lastAcked = 0
		h.mu.Unlock()
	case mmtp.TStartAck:
		bad := len(body) >= 32 && string(body[8:32]) != mmtp.PadRight("", 24)
		h.mu.Lock()
		h.lastAcked = 0
		if bad && h.HubStartReq {
			h.InvalidStartAck++
		}
		h.mu.Unlock()
		if bad && h.HubStartReq {
			h.write(mmtp.TDcnxReq, mmtp.DcnxReqBody(5, 0))
		}
	case mmtp.TData:
		seq, admin, app, err := mmtp.ParseDataBody(body)
		h.mu.Lock()
		defer h.mu.Unlock()
		if err != nil {
			h.SeqErrors++
			return
		}
		if n := int64(len(h.Received)); seq != n+1 {
			h.SeqErrors++
			if h.ReplyErrors {
				code := 1
				if seq <= n {
					code = 2
				}
				go h.write(mmtp.TError, mmtp.ErrorBody(code, 0, n+1, nil))
			}
			return
		}
		h.Received = append(h.Received, Msg{seq, append([]byte(nil), admin...), append([]byte(nil), app...)})
		if out := seq - h.lastAcked; out > h.MaxOutstanding {
			h.MaxOutstanding = out
		}
	case mmtp.TSyncReq:
		h.mu.Lock()
		h.SyncReqs++
		last := int64(len(h.Received))
		var id string
		if last > 0 {
			id = string(h.Received[last-1].Admin[2:26])
		}
		drop := h.DropAcks
		lat := h.AckLatency
		h.mu.Unlock()
		if drop {
			return
		}
		go func() {
			if lat > 0 {
				time.Sleep(lat)
			}
			h.mu.Lock()
			h.lastAcked = last
			h.mu.Unlock()
			h.write(mmtp.TSyncAck, mmtp.SyncAckBody(last, id))
		}()
	case mmtp.TSyncAck:
		h.mu.Lock()
		h.ClientSyncAcks++
		h.LastSyncAck, _ = atoi(body[:8])
		h.mu.Unlock()
	case mmtp.THeartbeat:
		h.mu.Lock()
		h.Heartbeats++
		h.mu.Unlock()
	case mmtp.TService:
		if len(body) >= 4 && string(body[:4]) == "PONG" {
			h.mu.Lock()
			h.Pongs++
			h.mu.Unlock()
		}
	case mmtp.TError:
		h.mu.Lock()
		h.Errors++
		h.mu.Unlock()
	case mmtp.TDcnxReq:
		h.mu.Lock()
		h.Dcnx = true
		h.mu.Unlock()
		h.write(mmtp.TDcnxAck, body[2:10])
		time.Sleep(10 * time.Millisecond)
		h.mu.Lock()
		if h.conn != nil {
			h.conn.Close()
		}
		h.mu.Unlock()
	}
}

func atoi(b []byte) (int64, error) {
	var n int64
	for _, c := range b {
		if c < '0' || c > '9' {
			return 0, fmt.Errorf("bad")
		}
		n = n*10 + int64(c-'0')
	}
	return n, nil
}

// Stat is a race-free copy of the hub's observations.
type Stat struct {
	Received        []Msg
	SeqErrors       int
	SyncReqs        int
	Heartbeats      int
	Pongs           int
	Dcnx            bool
	StartReqs       int
	Errors          int
	MaxOutstanding  int64
	ClientSyncAcks  int
	LastSyncAck     int64
	InvalidStartAck int
	BadFrames       int
}

func (h *Hub) Stat() Stat {
	h.mu.Lock()
	defer h.mu.Unlock()
	return Stat{append([]Msg(nil), h.Received...), h.SeqErrors, h.SyncReqs, h.Heartbeats, h.Pongs, h.Dcnx,
		h.StartReqs, h.Errors, h.MaxOutstanding, h.ClientSyncAcks, h.LastSyncAck, h.InvalidStartAck, h.BadFrames}
}

// SetDropAcks toggles the "silent hub" behaviour at runtime.
func (h *Hub) SetDropAcks(v bool) { h.mu.Lock(); h.DropAcks = v; h.mu.Unlock() }
