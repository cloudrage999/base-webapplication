package main

import (
	"sync"
	"time"
)

// Response is one hub DATA-MSG received by a receiver session.
type Response struct {
	Cursor      uint64 `json:"cursor"`
	Seq         int64  `json:"seq"`
	MsgID       string `json:"msg_id"`
	OrderID     string `json:"order_id"`     // app[0:16]
	MessageType string `json:"message_type"` // app[16:20]
	AppData     string `json:"app_data"`
	RecvUnixNs  int64  `json:"recv_ns"`
	Processed   bool   `json:"processed,omitempty"` // hubd already gated it and applied it via respd
}

// ring is a bounded, cursor-addressed buffer of responses with long-poll support. A consumer that falls
// more than `cap` behind loses the oldest responses; it is told how many (Read's dropped result) and the
// loss is counted in the metrics, never silent.
type ring struct {
	mu      sync.Mutex
	buf     []Response
	cap     int
	next    uint64 // cursor of the NEXT response (first is 1)
	dropped uint64
	notify  chan struct{}
}

func newRing(capacity int) *ring {
	return &ring{buf: make([]Response, capacity), cap: capacity, next: 1, notify: make(chan struct{})}
}

func (r *ring) Add(resp Response) {
	r.mu.Lock()
	resp.Cursor = r.next
	r.buf[r.next%uint64(r.cap)] = resp
	r.next++
	ch := r.notify
	r.notify = make(chan struct{})
	r.mu.Unlock()
	close(ch)
}

func (r *ring) oldestLocked() uint64 {
	if r.next-1 <= uint64(r.cap) {
		return 1
	}
	return r.next - uint64(r.cap)
}

// Read returns up to max responses with cursor > after. dropped = how many responses between `after`
// and the oldest still available were overwritten before the consumer read them.
func (r *ring) Read(after uint64, max int) (out []Response, last uint64, dropped uint64) {
	r.mu.Lock()
	defer r.mu.Unlock()
	start := after + 1
	if o := r.oldestLocked(); start < o {
		dropped = o - start
		start = o
		r.dropped += dropped
	}
	for c := start; c < r.next && len(out) < max; c++ {
		out = append(out, r.buf[c%uint64(r.cap)])
	}
	last = after
	if n := len(out); n > 0 {
		last = out[n-1].Cursor
	} else if dropped > 0 {
		last = start - 1
	}
	return
}

// Wait blocks until something newer than `after` exists, or d elapses.
func (r *ring) Wait(after uint64, d time.Duration) {
	r.mu.Lock()
	if r.next-1 > after {
		r.mu.Unlock()
		return
	}
	ch := r.notify
	r.mu.Unlock()
	select {
	case <-ch:
	case <-time.After(d):
	}
}

func (r *ring) Stats() (head uint64, dropped uint64, depth int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	d := int(r.next - 1)
	if d > r.cap {
		d = r.cap
	}
	return r.next - 1, r.dropped, d
}
