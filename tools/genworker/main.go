// genworker: consumes order-generation chunk jobs from a Redis Stream (consumer group), encodes them with the
// byte-exact Go port of the Python encoder, writes each chunk to the shared spool volume and reports completion.
//
// Job protocol (all keys live on the control Redis; every key expires, nothing here is durable state):
//
//	genjob:<job>          JSON Meta, written once per job by the API
//	genjobs (stream)      one entry per chunk: job=<id> chunk=<n> data=<JSON Chunk>
//	<SPOOL>/<job>.<n>.part  the finished chunk (lines joined with \n, trailing \n); renamed into place atomically
//	genq:<job> (list)     one JSON {"chunk":n,"count":N,"warnings":[..],"err":""} per finished chunk
//	genworker:hb:<id>     heartbeat (TTL 15 s) so the API only dispatches while at least one worker is alive
//
// A worker that dies mid-chunk leaves the entry pending; XAUTOCLAIM hands it to another worker after 60 s, and the API
// computes any chunk that is still missing after its own deadline locally, so a dead worker never loses an order.
package main

import (
	crand "crypto/rand"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"log"
	"math/rand/v2"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

const (
	stream = "genjobs"
	group  = "genworkers"
)

var (
	chunksDone atomic.Int64
	ordersDone atomic.Int64
	errorsSeen atomic.Int64
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func readSecret() string {
	if f := os.Getenv("REDIS_PASSWORD_FILE"); f != "" {
		if b, err := os.ReadFile(f); err == nil {
			return strings.TrimSpace(string(b))
		}
	}
	return os.Getenv("REDIS_PASSWORD")
}

type result struct {
	Chunk    int      `json:"chunk"`
	Count    int      `json:"count"`
	Warnings []string `json:"warnings,omitempty"`
	Err      string   `json:"err,omitempty"`
}

type worker struct {
	id, addr, pass, spool string
	mu                    sync.Mutex
	metas                 map[string]Meta
}

func (w *worker) meta(rc *redisConn, job string) (Meta, error) {
	w.mu.Lock()
	m, ok := w.metas[job]
	w.mu.Unlock()
	if ok {
		return m, nil
	}
	v, err := rc.do(10*time.Second, "GET", "genjob:"+job)
	if err != nil {
		return m, err
	}
	s, _ := v.(string)
	if s == "" {
		return m, fmt.Errorf("job %s has no metadata (expired?)", job)
	}
	if err := json.Unmarshal([]byte(s), &m); err != nil {
		return m, err
	}
	w.mu.Lock()
	if len(w.metas) > 64 {
		w.metas = map[string]Meta{}
	}
	w.metas[job] = m
	w.mu.Unlock()
	return m, nil
}

func newRNG() *rand.Rand {
	var b [16]byte
	_, _ = crand.Read(b[:])
	return rand.New(rand.NewPCG(binary.LittleEndian.Uint64(b[:8]), binary.LittleEndian.Uint64(b[8:])))
}

// handle processes one stream entry and always ends with exactly one result pushed for it.
func (w *worker) handle(rc *redisConn, rng *rand.Rand, id string, f map[string]string) {
	job := f["job"]
	n, _ := strconv.Atoi(f["chunk"])
	res := result{Chunk: n}
	func() {
		m, err := w.meta(rc, job)
		if err != nil {
			res.Err = err.Error()
			return
		}
		var c Chunk
		if err := json.Unmarshal([]byte(f["data"]), &c); err != nil {
			res.Err = "bad chunk: " + err.Error()
			return
		}
		lines, warns, err := NewEncoder(m, rng).Build(c)
		if err != nil {
			res.Err = err.Error()
			return
		}
		part := filepath.Join(w.spool, fmt.Sprintf("%s.%d.part", job, n))
		tmp := part + ".tmp"
		if err := os.WriteFile(tmp, []byte(strings.Join(lines, "\n")+"\n"), 0o660); err != nil {
			res.Err = "spool write: " + err.Error()
			return
		}
		if err := os.Rename(tmp, part); err != nil {
			res.Err = "spool rename: " + err.Error()
			return
		}
		res.Count, res.Warnings = len(lines), warns
		ordersDone.Add(int64(len(lines)))
	}()
	if res.Err != "" {
		errorsSeen.Add(1)
		log.Printf("job %s chunk %d: %s", job, n, res.Err)
	}
	b, _ := json.Marshal(res)
	q := "genq:" + job
	_, _ = rc.do(10*time.Second, "RPUSH", q, string(b))
	_, _ = rc.do(10*time.Second, "EXPIRE", q, 3600)
	_, _ = rc.do(10*time.Second, "XACK", stream, group, id)
	_, _ = rc.do(10*time.Second, "XDEL", stream, id)
	chunksDone.Add(1)
}

func fields(v any) map[string]string {
	arr, _ := v.([]any)
	out := map[string]string{}
	for i := 0; i+1 < len(arr); i += 2 {
		k, _ := arr[i].(string)
		s, _ := arr[i+1].(string)
		out[k] = s
	}
	return out
}

// entries flattens XREADGROUP / XAUTOCLAIM replies into (id, fields) pairs.
func entries(list any) (ids []string, fs []map[string]string) {
	arr, _ := list.([]any)
	for _, e := range arr {
		pair, _ := e.([]any)
		if len(pair) != 2 {
			continue
		}
		id, _ := pair[0].(string)
		ids, fs = append(ids, id), append(fs, fields(pair[1]))
	}
	return
}

func (w *worker) loop(stop <-chan struct{}, wid int) {
	rng := newRNG()
	consumer := fmt.Sprintf("%s-%d", w.id, wid)
	for {
		select {
		case <-stop:
			return
		default:
		}
		rc, err := dialRedis(w.addr, w.pass)
		if err != nil {
			log.Printf("redis: %v (retry in 3 s)", err)
			time.Sleep(3 * time.Second)
			continue
		}
		if wid == 0 {
			_, _ = rc.do(10*time.Second, "XGROUP", "CREATE", stream, group, "$", "MKSTREAM") // BUSYGROUP is fine
		}
		lastClaim := time.Now()
		for err == nil {
			select {
			case <-stop:
				rc.Close()
				return
			default:
			}
			if time.Since(lastClaim) > 20*time.Second { // take over chunks a dead worker left pending
				lastClaim = time.Now()
				if r, e := rc.do(10*time.Second, "XAUTOCLAIM", stream, group, consumer, 60000, "0-0", "COUNT", 5); e == nil {
					if a, _ := r.([]any); len(a) >= 2 {
						ids, fs := entries(a[1])
						for i := range ids {
							w.handle(rc, rng, ids[i], fs[i])
						}
					}
				}
			}
			var r any
			r, err = rc.do(10*time.Second, "XREADGROUP", "GROUP", group, consumer, "COUNT", 1, "BLOCK", 2000, "STREAMS", stream, ">")
			if err != nil {
				if strings.Contains(err.Error(), "NOGROUP") {
					_, _ = rc.do(10*time.Second, "XGROUP", "CREATE", stream, group, "$", "MKSTREAM")
					err = nil
				}
				continue
			}
			streams, _ := r.([]any)
			for _, s := range streams {
				sp, _ := s.([]any)
				if len(sp) == 2 {
					ids, fs := entries(sp[1])
					for i := range ids {
						w.handle(rc, rng, ids[i], fs[i])
					}
				}
			}
		}
		rc.Close()
		log.Printf("connection lost: %v", err)
		time.Sleep(time.Second)
	}
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		c := http.Client{Timeout: 2 * time.Second}
		resp, err := c.Get("http://127.0.0.1" + env("GENWORKER_HTTP", ":9400") + "/healthz")
		if err != nil || resp.StatusCode != 200 {
			os.Exit(1)
		}
		return
	}
	host, _ := os.Hostname()
	w := &worker{id: env("WORKER_ID", host), addr: env("REDIS_ADDR", "redis-ctl:6379"), pass: readSecret(),
		spool: env("GEN_SPOOL_DIR", "/spool"), metas: map[string]Meta{}}
	conc, _ := strconv.Atoi(env("GENWORKER_CONCURRENCY", "2"))
	if conc < 1 {
		conc = 1
	}
	stop := make(chan struct{})
	go func() {
		c := make(chan os.Signal, 1)
		signal.Notify(c, syscall.SIGINT, syscall.SIGTERM)
		<-c
		close(stop)
	}()
	for i := 0; i < conc; i++ {
		go w.loop(stop, i)
	}
	go func() { // heartbeat
		for {
			if rc, err := dialRedis(w.addr, w.pass); err == nil {
				b, _ := json.Marshal(map[string]any{"ts": time.Now().Unix(), "concurrency": conc})
				_, _ = rc.do(5*time.Second, "SET", "genworker:hb:"+w.id, string(b), "EX", 15)
				rc.Close()
			}
			select {
			case <-stop:
				return
			case <-time.After(5 * time.Second):
			}
		}
	}()
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(rw http.ResponseWriter, _ *http.Request) { fmt.Fprint(rw, "ok") })
	mux.HandleFunc("GET /metrics", func(rw http.ResponseWriter, _ *http.Request) {
		fmt.Fprintf(rw, "genworker_chunks_total %d\ngenworker_orders_total %d\ngenworker_errors_total %d\n", chunksDone.Load(), ordersDone.Load(), errorsSeen.Load())
	})
	srv := &http.Server{Addr: env("GENWORKER_HTTP", ":9400"), Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	go func() { _ = srv.ListenAndServe() }()
	log.Printf("genworker %s up: redis=%s spool=%s concurrency=%d", w.id, w.addr, w.spool, conc)
	<-stop
	time.Sleep(500 * time.Millisecond)
}
