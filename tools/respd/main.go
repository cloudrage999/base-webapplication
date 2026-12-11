// respd -- Redis-side response state machine for the market simulator backends.
//
// A backend batches the hub responses of one session (already gated/normalised in Python) and sends them
// here; respd does what TradingSessionManager.process_responses_batch does after the gate:
//
//	MGET records -> apply rules (apply.go) -> SETEX changed records + HINCRBY counters (one pipeline)
//
// and replies with the indexes of the responses that must be broadcast.  It runs on its own cores, so the
// backend's event loop only pays for packing the batch (~1-2 us/response instead of ~10).
//
// Protocol (big endian), request:  u32 len | u8 ver(1) | u16 prefixLen prefix | u16 statsLen stats |
//
//	u32 ttl | u8 nowLen now | u32 count | count x { u8 nidLen nid | u8 mtLen mt | u32 dataLen data }
//
// reply:   u32 len | u8 status(0 ok / 1 error) | ok: u32 n | n x u32 index   error: utf8 message
package main

import (
	"bufio"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var (
	pool                            *redisPool
	nBatches, nItems, nErrors, nOut atomic.Int64
	busyNanos                       atomic.Int64
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}
func secret(name string) string {
	if p := os.Getenv(name + "_FILE"); p != "" {
		b, err := os.ReadFile(p)
		if err != nil {
			log.Fatalf("%s_FILE unreadable: %v", name, err)
		}
		return strings.TrimSpace(string(b))
	}
	return os.Getenv(name)
}

type item struct{ nid, mt, data string }

func parse(p []byte) (prefix, stats string, ttl int, now string, items []item, err error) {
	defer func() {
		if recover() != nil {
			err = errors.New("malformed request")
		}
	}()
	if p[0] != 1 {
		return "", "", 0, "", nil, errors.New("unsupported version")
	}
	o := 1
	u8 := func() int { v := int(p[o]); o++; return v }
	u16 := func() int { v := int(binary.BigEndian.Uint16(p[o:])); o += 2; return v }
	u32 := func() int { v := int(binary.BigEndian.Uint32(p[o:])); o += 4; return v }
	str := func(n int) string { s := string(p[o : o+n]); o += n; return s }
	prefix = str(u16())
	stats = str(u16())
	ttl = u32()
	now = str(u8())
	n := u32()
	// every item is at least 6 bytes (u8 + u8 + u32 header); a count the frame cannot possibly hold would otherwise allocate
	// gigabytes from a 4-byte field before the bounds-checked reads fail
	if n < 0 || n > (len(p)-o)/6 {
		return "", "", 0, "", nil, errors.New("item count exceeds frame")
	}
	items = make([]item, n)
	for i := range items {
		nid := str(u8())
		mt := str(u8())
		items[i] = item{nid, mt, str(u32())}
	}
	return
}

// process mirrors process_responses_batch from the MGET onward and returns the indexes to broadcast.
func process(prefix, stats string, ttl int, now string, items []item) ([]uint32, error) {
	T0 := time.Now()
	uniq := make([]string, 0, len(items))
	seen := make(map[string]int, len(items))
	for _, it := range items {
		if _, ok := seen[it.nid]; !ok {
			seen[it.nid] = len(uniq)
			uniq = append(uniq, it.nid)
		}
	}
	c, err := pool.get()
	if err != nil {
		return nil, err
	}
	healthy := false
	defer func() { pool.put(c, healthy) }()

	cmd := []byte{}
	args := make([][]byte, 0, len(uniq)+1)
	args = append(args, []byte("MGET"))
	for _, u := range uniq {
		args = append(args, []byte(prefix+u))
	}
	cmd = appendCmd(cmd, args...)
	_ = c.c.SetDeadline(time.Now().Add(15 * time.Second))
	if _, err := c.c.Write(cmd); err != nil {
		return nil, err
	}
	rep, err := c.readReply()
	if err != nil {
		healthy = !errors.Is(err, io.EOF) && errors.Is(err, errRedis)
		return nil, err
	}
	vals := rep.([]any)
	T1 := time.Now()

	recs := make(map[string]*record, len(uniq))
	for i, v := range vals {
		if v == nil {
			continue
		}
		r, err := decodeRecord(v.([]byte))
		if err != nil {
			return nil, fmt.Errorf("record %s: %w", uniq[i], err)
		}
		recs[uniq[i]] = r
	}

	// group by order: records are independent, so decode/apply/encode run in parallel across cores while each
	// record still sees its own responses strictly in wire order.
	type job struct {
		nid   string
		idx   []int
		raw   []byte
		rec   *record
		keep  []int
		delta [4]int
		enc   []byte
		err   error
	}
	jobs := make([]*job, 0, len(uniq))
	byNid := make(map[string]*job, len(uniq))
	for i, v := range vals {
		if v == nil {
			continue
		}
		j := &job{nid: uniq[i], raw: v.([]byte)}
		jobs = append(jobs, j)
		byNid[uniq[i]] = j
	}
	for i, it := range items {
		if j := byNid[it.nid]; j != nil {
			j.idx = append(j.idx, i)
		}
	}
	work := func(j *job) {
		r, err := decodeRecord(j.raw)
		if err != nil {
			j.err = fmt.Errorf("record %s: %w", j.nid, err)
			return
		}
		for _, i := range j.idx {
			if !r.apply(items[i].mt, items[i].data, now, &j.delta) {
				j.keep = append(j.keep, i)
			}
		}
		if len(j.keep) > 0 {
			j.enc, j.err = r.encode()
		}
	}
	if len(jobs) < 24 {
		for _, j := range jobs {
			work(j)
		}
	} else {
		var wg sync.WaitGroup
		w := runtime.GOMAXPROCS(0)
		chunk := (len(jobs) + w - 1) / w
		for s := 0; s < len(jobs); s += chunk {
			e := s + chunk
			if e > len(jobs) {
				e = len(jobs)
			}
			wg.Add(1)
			go func(part []*job) {
				defer wg.Done()
				for _, j := range part {
					work(j)
				}
			}(jobs[s:e])
		}
		wg.Wait()
	}
	T2 := time.Now()
	var delta [4]int
	keepFlag := make([]bool, len(items))
	for _, j := range jobs {
		if j.err != nil {
			return nil, j.err
		}
		for d := range delta {
			delta[d] += j.delta[d]
		}
		for _, i := range j.keep {
			keepFlag[i] = true
		}
	}
	var out []uint32
	for i := range items {
		if keepFlag[i] {
			out = append(out, uint32(i))
		}
	}

	var pipe []byte
	nCmd := 0
	ttlB := []byte(strconv.Itoa(ttl))
	for _, j := range jobs {
		if len(j.keep) == 0 {
			continue
		}
		pipe = appendCmd(pipe, []byte("SETEX"), []byte(prefix+j.nid), ttlB, j.enc)
		nCmd++
	}
	for d, f := range []string{"accepted", "rejected", "executed", "pending"} {
		if v := delta[d]; v != 0 {
			pipe = appendCmd(pipe, []byte("HINCRBY"), []byte(stats), []byte(f), []byte(strconv.Itoa(v)))
			nCmd++
		}
	}
	T3 := time.Now()
	defer func() {
		log.Printf("mget=%v work=%v build=%v pipe=%v n=%d", T1.Sub(T0), T2.Sub(T1), T3.Sub(T2), time.Since(T3), len(items))
	}()
	if nCmd > 0 {
		_ = c.c.SetDeadline(time.Now().Add(15 * time.Second))
		if _, err := c.c.Write(pipe); err != nil {
			return nil, err
		}
		var first error
		for i := 0; i < nCmd; i++ {
			if _, err := c.readReply(); err != nil {
				if !errors.Is(err, errRedis) {
					return nil, err
				}
				if first == nil {
					first = err
				}
			}
		}
		healthy = true
		if first != nil {
			return nil, first
		}
	}
	healthy = true
	return out, nil
}

func serve(conn net.Conn) {
	defer conn.Close()
	if tc, ok := conn.(*net.TCPConn); ok {
		_ = tc.SetNoDelay(true)
	}
	rd := bufio.NewReaderSize(conn, 1<<20)
	hdr := make([]byte, 4)
	for {
		if _, err := io.ReadFull(rd, hdr); err != nil {
			return
		}
		n := binary.BigEndian.Uint32(hdr)
		if n == 0 || n > 256<<20 {
			return
		}
		p := make([]byte, n)
		if _, err := io.ReadFull(rd, p); err != nil {
			return
		}
		t0 := time.Now()
		var reply []byte
		prefix, stats, ttl, now, items, err := parse(p)
		var out []uint32
		if err == nil {
			out, err = process(prefix, stats, ttl, now, items)
		}
		busyNanos.Add(int64(time.Since(t0)))
		if err != nil {
			nErrors.Add(1)
			msg := []byte(err.Error())
			reply = make([]byte, 4+1+len(msg))
			binary.BigEndian.PutUint32(reply, uint32(1+len(msg)))
			reply[4] = 1
			copy(reply[5:], msg)
		} else {
			nBatches.Add(1)
			nItems.Add(int64(len(items)))
			nOut.Add(int64(len(out)))
			reply = make([]byte, 4+1+4+4*len(out))
			binary.BigEndian.PutUint32(reply, uint32(1+4+4*len(out)))
			binary.BigEndian.PutUint32(reply[5:], uint32(len(out)))
			for i, ix := range out {
				binary.BigEndian.PutUint32(reply[9+4*i:], ix)
			}
		}
		if _, err := conn.Write(reply); err != nil {
			return
		}
	}
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		c, err := net.DialTimeout("tcp", "127.0.0.1:"+env("RESPD_METRICS_PORT", "9102"), 2*time.Second)
		if err != nil {
			os.Exit(1)
		}
		c.Close()
		return
	}
	pool = newPool(env("REDIS_ADDR", "redis:6379"), secret("REDIS_PASSWORD"), env("REDIS_DB", "0"), 64)
	ln, err := net.Listen("tcp", env("RESPD_LISTEN", ":7070"))
	if err != nil {
		log.Fatal(err)
	}
	go func() {
		http.HandleFunc("/metrics", func(w http.ResponseWriter, _ *http.Request) {
			fmt.Fprintf(w, "marketsim_respd_batches_total %d\nmarketsim_respd_items_total %d\nmarketsim_respd_broadcast_total %d\nmarketsim_respd_errors_total %d\nmarketsim_respd_busy_seconds_total %.3f\n",
				nBatches.Load(), nItems.Load(), nOut.Load(), nErrors.Load(), float64(busyNanos.Load())/1e9)
		})
		log.Fatal(http.ListenAndServe(":"+env("RESPD_METRICS_PORT", "9102"), nil))
	}()
	log.Printf("respd listening on %s, redis %s", ln.Addr(), env("REDIS_ADDR", "redis:6379"))
	for {
		c, err := ln.Accept()
		if err != nil {
			log.Fatal(err)
		}
		go serve(c)
	}
}
