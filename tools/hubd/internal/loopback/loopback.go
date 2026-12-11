// Package loopback is a stand-alone MMTP hub that answers every order itself, so the whole application
// (UI -> backend -> hubd -> hub -> response feed -> UI) can be exercised with no real hub or trading engine.
//
// It has two listeners, like a real hub has a plugin and a plugout side:
//
//	In  (orders IN):   the app connects as a SENDER. Every DATA-MSG is checked (sequence) and turned into responses.
//	Out (responses OUT): the app connects as a RECEIVER. Responses are pushed here, with their own sequence.
//
// Response modes (what each order turns into):
//
//	ack    one accept  (type 0172)
//	fill   accept (0172) then fill (0105)
//	reject one reject  (type RejectType, default 0144)
//	echo   the order bytes sent back unchanged
//	drop   nothing (an order that vanishes)
//
// Only the order id (app[0:16]) and the type (app[16:20]) are interpreted, the rest of an order is opaque.
// Responses produced while no receiver is connected wait in a bounded queue and are delivered after the next START.
//
// This measures the application's own path (backend, hubd, wire format, UI). It says nothing about a real hub's
// speed or behaviour: latency is whatever Delay is set to.
package loopback

import (
	"bufio"
	"fmt"
	"io"
	"net"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"marketsim/hubd/mmtp"
)

type Mode string

const (
	ModeAck    Mode = "ack"
	ModeFill   Mode = "fill"
	ModeReject Mode = "reject"
	ModeEcho   Mode = "echo"
	ModeDrop   Mode = "drop"
)

func ParseMode(s string) (Mode, error) {
	switch m := Mode(strings.ToLower(strings.TrimSpace(s))); m {
	case ModeAck, ModeFill, ModeReject, ModeEcho, ModeDrop:
		return m, nil
	}
	return "", fmt.Errorf("unknown loopback mode %q (ack|fill|reject|echo|drop)", s)
}

type Config struct {
	InAddr, OutAddr string            // listen addresses ("127.0.0.1:0" for tests)
	Mode            Mode              // default ack
	Delay           time.Duration     // delay before a response is queued
	RejectType      string            // 4 chars, default 0144
	Accounts        map[string]string // username -> password; nil/empty = open (anything is accepted)
	QueueMax        int               // bounded response queue (default 100000)
	MaxConns        int               // per listener; extra connections get CONX-NACK 7 (0 = unlimited)
}

type Stats struct {
	OrdersIn, ResponsesOut, Dropped, SeqErrors, Queued int64
	InConns, OutConns                                  int
}

type Hub struct {
	cfg      Config
	inLn     net.Listener
	outLn    net.Listener
	mode     atomic.Value // Mode
	delay    atomic.Int64
	ordersIn atomic.Int64
	respOut  atomic.Int64
	dropped  atomic.Int64
	seqErrs  atomic.Int64

	mu      sync.Mutex
	queue   [][]byte // app payloads waiting for a receiver
	outs    map[*conn]bool
	ins     map[*conn]bool
	pending chan struct{}
	closed  bool
}

type conn struct {
	c      net.Conn
	wmu    sync.Mutex
	out    bool
	nextTx int64 // out side: next sequence to push
	rx     int64 // in side: last accepted sequence
	ready  bool  // out side: START completed
}

func (c *conn) write(b []byte) error {
	c.wmu.Lock()
	defer c.wmu.Unlock()
	_, err := c.c.Write(b)
	return err
}

func Start(cfg Config) (*Hub, error) {
	if cfg.Mode == "" {
		cfg.Mode = ModeAck
	}
	if cfg.RejectType == "" {
		cfg.RejectType = "0144"
	}
	if cfg.QueueMax <= 0 {
		cfg.QueueMax = 100000
	}
	h := &Hub{cfg: cfg, outs: map[*conn]bool{}, ins: map[*conn]bool{}, pending: make(chan struct{}, 1)}
	h.mode.Store(cfg.Mode)
	h.delay.Store(int64(cfg.Delay))
	var err error
	if h.inLn, err = net.Listen("tcp", cfg.InAddr); err != nil {
		return nil, err
	}
	if h.outLn, err = net.Listen("tcp", cfg.OutAddr); err != nil {
		h.inLn.Close()
		return nil, err
	}
	go h.accept(h.inLn, false)
	go h.accept(h.outLn, true)
	go h.pump()
	return h, nil
}

func (h *Hub) InAddr() string  { return h.inLn.Addr().String() }
func (h *Hub) OutAddr() string { return h.outLn.Addr().String() }

// SetDelay changes the response delay at runtime.
func (h *Hub) SetDelay(d time.Duration) { h.delay.Store(int64(d)) }

func (h *Hub) Mode() Mode     { return h.mode.Load().(Mode) }
func (h *Hub) SetMode(m Mode) { h.mode.Store(m) }

func (h *Hub) Close() {
	h.mu.Lock()
	h.closed = true
	for c := range h.outs {
		c.c.Close()
	}
	for c := range h.ins {
		c.c.Close()
	}
	h.mu.Unlock()
	h.inLn.Close()
	h.outLn.Close()
	select {
	case h.pending <- struct{}{}:
	default:
	}
}

func (h *Hub) Stats() Stats {
	h.mu.Lock()
	defer h.mu.Unlock()
	return Stats{h.ordersIn.Load(), h.respOut.Load(), h.dropped.Load(), h.seqErrs.Load(), int64(len(h.queue)), len(h.ins), len(h.outs)}
}

func (h *Hub) accept(ln net.Listener, out bool) {
	for {
		c, err := ln.Accept()
		if err != nil {
			return
		}
		go h.serve(&conn{c: c, out: out, nextTx: 1})
	}
}

func (h *Hub) wake() {
	select {
	case h.pending <- struct{}{}:
	default:
	}
}

func (h *Hub) enqueue(app []byte) {
	h.mu.Lock()
	if len(h.queue) >= h.cfg.QueueMax {
		h.mu.Unlock()
		h.dropped.Add(1)
		return
	}
	h.queue = append(h.queue, app)
	h.mu.Unlock()
	h.wake()
}

// pump drains the queue to the ready receiver connections (round-robin by sequence of arrival).
func (h *Hub) pump() {
	rr := 0
	for range h.pending {
		for {
			h.mu.Lock()
			if h.closed {
				h.mu.Unlock()
				return
			}
			var ready []*conn
			for c := range h.outs {
				if c.ready {
					ready = append(ready, c)
				}
			}
			if len(h.queue) == 0 || len(ready) == 0 {
				h.mu.Unlock()
				break
			}
			app := h.queue[0]
			h.queue = h.queue[1:]
			c := ready[rr%len(ready)]
			rr++
			seq := c.nextTx
			c.nextTx++
			h.mu.Unlock()
			admin, _ := mmtp.M0Admin(int(seq%999999)+1, time.Now().Format("0102150405")+"00", "001")
			if err := c.write(mmtp.AppendData(nil, seq, admin, app)); err != nil {
				c.c.Close()
				continue
			}
			h.respOut.Add(1)
		}
	}
}

func (h *Hub) responses(order []byte) [][]byte {
	if len(order) < 20 {
		h.dropped.Add(1)
		return nil
	}
	id := string(order[:16])
	mk := func(typ string, tail string) []byte { return []byte(id + mmtp.PadRight(typ, 4) + tail) }
	switch h.Mode() {
	case ModeAck:
		return [][]byte{mk("0172", "")}
	case ModeFill:
		return [][]byte{mk("0172", ""), mk("0105", "")}
	case ModeReject:
		return [][]byte{mk(h.cfg.RejectType, "")}
	case ModeEcho:
		return [][]byte{append([]byte(nil), order...)}
	}
	return nil
}

func (h *Hub) nack(c *conn, code int) {
	c.write(mmtp.Frame(nil, mmtp.TConnNack, []byte(fmt.Sprintf("%02d", code))))
}

func (h *Hub) serve(c *conn) {
	defer c.c.Close()
	defer func() {
		h.mu.Lock()
		delete(h.ins, c)
		delete(h.outs, c)
		h.mu.Unlock()
	}()
	r := bufio.NewReaderSize(c.c, 1<<20)
	hdr := make([]byte, mmtp.HeaderLen)
	registered := false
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
			c.write(mmtp.Frame(nil, mmtp.TError, mmtp.ErrorBody(mmtp.ErrInvalidMessage, 0, 0, nil)))
			continue
		}
		body := rest[:len(rest)-1]
		switch typ {
		case mmtp.TConnReq:
			if size != 47 {
				c.write(mmtp.Frame(nil, mmtp.TError, mmtp.ErrorBody(mmtp.ErrFieldInvalid, 1, 0, nil)))
				continue
			}
			user := strings.TrimSpace(string(body[:11]))
			ver := string(body[11:15])
			pass := strings.TrimSpace(string(body[31:39]))
			if ver != "0217" {
				h.nack(c, 5)
				return
			}
			if len(h.cfg.Accounts) > 0 {
				want, ok := h.cfg.Accounts[user]
				if !ok {
					h.nack(c, 3)
					return
				}
				if want != pass {
					h.nack(c, 1)
					return
				}
			}
			h.mu.Lock()
			set := h.ins
			if c.out {
				set = h.outs
			}
			if h.cfg.MaxConns > 0 && len(set) >= h.cfg.MaxConns {
				h.mu.Unlock()
				h.nack(c, 7)
				return
			}
			set[c] = true
			h.mu.Unlock()
			registered = true
			c.write(mmtp.Frame(nil, mmtp.TConnAck, body[15:31]))
		case mmtp.TStartReq:
			if !registered {
				c.write(mmtp.Frame(nil, mmtp.TStartNack, []byte("02")))
				continue
			}
			id := string(body[:min(24, len(body))])
			c.write(mmtp.Frame(nil, mmtp.TStartAck, mmtp.StartAckBody(1, id)))
			h.mu.Lock()
			c.rx, c.nextTx, c.ready = 0, 1, c.out
			h.mu.Unlock()
			if c.out {
				h.wake()
			}
		case mmtp.TData:
			if c.out || !registered {
				c.write(mmtp.Frame(nil, mmtp.TError, mmtp.ErrorBody(mmtp.ErrOutOfContext, 0, 0, nil)))
				continue
			}
			seq, _, app, err := mmtp.ParseDataBody(body)
			if err != nil {
				c.write(mmtp.Frame(nil, mmtp.TError, mmtp.ErrorBody(mmtp.ErrInvalidMessage, 0, 0, nil)))
				continue
			}
			if seq != c.rx+1 {
				h.seqErrs.Add(1)
				c.write(mmtp.Frame(nil, mmtp.TError, mmtp.ErrorBody(mmtp.ErrSeqInconsistency, 0, c.rx+1, nil)))
				continue
			}
			c.rx = seq
			h.ordersIn.Add(1)
			resp := h.responses(app)
			if d := time.Duration(h.delay.Load()); d > 0 && len(resp) > 0 {
				go func() {
					time.Sleep(d)
					for _, a := range resp {
						h.enqueue(a)
					}
				}()
			} else {
				for _, a := range resp {
					h.enqueue(a)
				}
			}
		case mmtp.TSyncReq:
			if c.out {
				continue
			}
			c.write(mmtp.Frame(nil, mmtp.TSyncAck, mmtp.SyncAckBody(c.rx, "")))
		case mmtp.TService:
			if len(body) >= 4 && string(body[:4]) == "PING" {
				c.write(mmtp.Frame(nil, mmtp.TService, mmtp.ServiceBody("PONG", body[8:])))
			}
		case mmtp.TDcnxReq:
			c.write(mmtp.Frame(nil, mmtp.TDcnxAck, body[2:min(10, len(body))]))
			return
		}
	}
}
