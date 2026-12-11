package main

// hubd -> respd push.
//
// Once the backend has told hubd a receiver session's push config (POST /v1/sessions/{id}/push), hubd
// does for that session what the backend used to do per response:
//
//	gate (order id numeric and >= start_counter)  ->  batch  ->  respd (Redis state machine)
//
// and puts into the ring ONLY the responses respd says must be broadcast, flagged processed=true. The
// backend then just fans them out to the WebSocket / Kafka and never touches Redis for them.
//
// Anything hubd cannot do itself is passed through untouched (processed=false) so the backend's own
// path handles it exactly as before: no push config yet, respd not configured, or respd unreachable
// (connect failure, nothing sent). A failure AFTER a request was written is not retried (respd may have
// applied it and the state machine is not idempotent); the batch is counted as lost, which is the same
// outcome as a Redis error on the Python path.

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// PushConfig is what the backend knows and hubd needs.
type PushConfig struct {
	Prefix       string `json:"prefix"`        // order_data:{uid}:{hub}:
	Stats        string `json:"stats"`         // session_stats:{uid}:{hub}
	TTL          int    `json:"ttl"`           // seconds
	StartCounter int64  `json:"start_counter"` // responses with order id below this are backlog
}

type pushStats struct {
	batches, items, forwarded, gatedOut, nonOrder atomic.Int64
	passthrough, errors, lost                     atomic.Int64
}

// respdClient: a small pool of TCP connections speaking respd's binary protocol.
type respdClient struct {
	addr      string
	mu        sync.Mutex
	free      []net.Conn
	downUntil atomic.Int64 // unix ns; circuit breaker after a connect failure
	retry     time.Duration
}

var errRespdDown = errors.New("respd unavailable")

func newRespdClient(addr string, retry time.Duration) *respdClient {
	return &respdClient{addr: addr, retry: retry}
}

func (c *respdClient) available() bool { return time.Now().UnixNano() >= c.downUntil.Load() }

func (c *respdClient) conn() (net.Conn, error) {
	c.mu.Lock()
	if n := len(c.free); n > 0 {
		cn := c.free[n-1]
		c.free = c.free[:n-1]
		c.mu.Unlock()
		return cn, nil
	}
	c.mu.Unlock()
	cn, err := net.DialTimeout("tcp", c.addr, time.Second)
	if err != nil {
		c.downUntil.Store(time.Now().Add(c.retry).UnixNano())
		return nil, fmt.Errorf("%w: %v", errRespdDown, err)
	}
	return cn, nil
}

func (c *respdClient) put(cn net.Conn, ok bool) {
	if !ok {
		cn.Close()
		return
	}
	c.mu.Lock()
	if len(c.free) < 8 {
		c.free = append(c.free, cn)
		c.mu.Unlock()
		return
	}
	c.mu.Unlock()
	cn.Close()
}

type pitem struct{ nid, mt, data string }

func packRequest(cfg *PushConfig, now string, items []pitem) []byte {
	n := 1 + 2 + len(cfg.Prefix) + 2 + len(cfg.Stats) + 4 + 1 + len(now) + 4
	for _, it := range items {
		n += 1 + len(it.nid) + 1 + len(it.mt) + 4 + len(it.data)
	}
	b := make([]byte, 4, 4+n)
	binary.BigEndian.PutUint32(b, uint32(n))
	b = append(b, 1)
	b = binary.BigEndian.AppendUint16(b, uint16(len(cfg.Prefix)))
	b = append(b, cfg.Prefix...)
	b = binary.BigEndian.AppendUint16(b, uint16(len(cfg.Stats)))
	b = append(b, cfg.Stats...)
	b = binary.BigEndian.AppendUint32(b, uint32(cfg.TTL))
	b = append(b, byte(len(now)))
	b = append(b, now...)
	b = binary.BigEndian.AppendUint32(b, uint32(len(items)))
	for _, it := range items {
		b = append(b, byte(len(it.nid)))
		b = append(b, it.nid...)
		b = append(b, byte(len(it.mt)))
		b = append(b, it.mt...)
		b = binary.BigEndian.AppendUint32(b, uint32(len(it.data)))
		b = append(b, it.data...)
	}
	return b
}

// process returns the indexes (into items) to broadcast. errRespdDown = nothing was sent.
func (c *respdClient) process(cfg *PushConfig, items []pitem) ([]uint32, error) {
	cn, err := c.conn()
	if err != nil {
		return nil, err
	}
	ok := false
	defer func() { c.put(cn, ok) }()
	_ = cn.SetDeadline(time.Now().Add(30 * time.Second))
	if _, err := cn.Write(packRequest(cfg, time.Now().UTC().Format("2006-01-02T15:04:05.000000"), items)); err != nil {
		return nil, err
	}
	var hdr [4]byte
	if _, err := io.ReadFull(cn, hdr[:]); err != nil {
		return nil, err
	}
	body := make([]byte, binary.BigEndian.Uint32(hdr[:]))
	if _, err := io.ReadFull(cn, body); err != nil {
		return nil, err
	}
	ok = true
	if len(body) < 1 {
		return nil, errors.New("empty respd reply")
	}
	if body[0] != 0 {
		return nil, fmt.Errorf("respd: %s", body[1:])
	}
	if len(body) < 5 {
		return nil, errors.New("short respd reply")
	}
	n := int(binary.BigEndian.Uint32(body[1:5]))
	if len(body) < 5+4*n {
		return nil, errors.New("short respd reply")
	}
	idx := make([]uint32, n)
	for i := range idx {
		idx[i] = binary.BigEndian.Uint32(body[5+4*i:])
	}
	return idx, nil
}

const pushBatchMax = 2000

// runPush is the per-receiver pipeline: in -> (gate, respd) -> ring. Exits when stop is closed.
func (e *entry) runPush(rc *respdClient, stop <-chan struct{}) {
	batch := make([]Response, 0, pushBatchMax)
	for {
		batch = batch[:0]
		select {
		case r := <-e.in:
			batch = append(batch, r)
		case <-stop:
			return
		}
	drain:
		for len(batch) < pushBatchMax {
			select {
			case r := <-e.in:
				batch = append(batch, r)
			default:
				break drain
			}
		}
		e.flush(rc, batch)
	}
}

func (e *entry) flush(rc *respdClient, batch []Response) {
	cfg := e.push.Load()
	if cfg == nil || rc == nil || !rc.available() {
		e.passthrough(batch)
		return
	}
	e.pstats.batches.Add(1)
	e.pstats.items.Add(int64(len(batch)))
	items := make([]pitem, 0, len(batch))
	src := make([]int, 0, len(batch)) // items[i] came from batch[src[i]]
	for i := range batch {
		raw := strings.TrimSpace(batch[i].OrderID)
		n, err := strconv.ParseInt(raw, 10, 64)
		if err != nil {
			e.pstats.nonOrder.Add(1) // hub system message: not one of our orders
			continue
		}
		if n < cfg.StartCounter {
			e.pstats.gatedOut.Add(1) // backlog from an earlier session
			continue
		}
		items = append(items, pitem{fmt.Sprintf("%016d", n), batch[i].MessageType, batch[i].AppData})
		src = append(src, i)
	}
	if len(items) == 0 {
		return
	}
	idx, err := rc.process(cfg, items)
	if err != nil {
		if errors.Is(err, errRespdDown) {
			// nothing was sent: let the backend's own path do the work
			e.pstats.errors.Add(1)
			e.passthrough(batch)
			return
		}
		e.pstats.errors.Add(1)
		e.pstats.lost.Add(int64(len(items)))
		e.lastErr.Store("respd: " + err.Error())
		logf("[%s] respd call failed, %d responses lost: %v", e.spec.ID, len(items), err)
		return
	}
	for _, k := range idx {
		if int(k) >= len(items) {
			continue
		}
		r := batch[src[k]]
		r.OrderID = items[k].nid
		r.Processed = true
		e.ring.Add(r)
	}
	e.pstats.forwarded.Add(int64(len(idx)))
}

func (e *entry) passthrough(batch []Response) {
	e.pstats.passthrough.Add(int64(len(batch)))
	for _, r := range batch {
		e.ring.Add(r)
	}
}
