// goload: the same user model as http_load.py, in Go, so the generator is not the bottleneck when thousands of users hit one
// backend slot. Standard library only (a minimal RFC 6455 client holds each user's WebSocket and answers pings).
//
//	cd tools/loadtest/goload && go build -o /tmp/goload . && /tmp/goload -users 3000 -accounts 200 -seconds 60
//
// Accounts lt_0001... must exist (http_load.py creates them, or: python tools/loadtest/http_load.py --users 1 --seconds 1).
package main

import (
	"bufio"
	"bytes"
	"crypto/rand"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math"
	mrand "math/rand"
	"net"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

type ep struct {
	w      int
	method string
	path   string
}

var mix = []ep{
	{25, "GET", "/api/scenarios/capture/status"}, {25, "GET", "/api/hubmetrics/live"},
	{8, "GET", "/api/workspace/notifications/unread-count"}, {8, "GET", "/api/workspace/chat/unread"},
	{5, "GET", "/api/dashboard/status"}, {4, "GET", "/api/sessions/list"}, {4, "GET", "/api/scenarios"},
	{3, "GET", "/api/workspace/overview"}, {3, "GET", "/api/dbcompare/overview"}, {3, "GET", "/api/workspace/tasks"},
	{3, "GET", "/api/health/pipeline"},
}

type acct struct {
	tok string
	uid int
}

type stats struct {
	mu     sync.Mutex
	lat    map[string][]float64
	status map[int]int
	errs   map[string]int
}

func (s *stats) add(p string, d time.Duration, code int, err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if err != nil {
		s.errs[strings.SplitN(err.Error(), ":", 2)[0]+" "+p]++
		return
	}
	s.lat[p] = append(s.lat[p], d.Seconds()*1000)
	s.status[code]++
	if code >= 400 {
		s.errs[strconv.Itoa(code)+" "+p]++
	}
}

func pct(xs []float64, p float64) float64 {
	if len(xs) == 0 {
		return 0
	}
	c := append([]float64(nil), xs...)
	sort.Float64s(c)
	i := int(p / 100 * float64(len(c)))
	if i >= len(c) {
		i = len(c) - 1
	}
	return math.Round(c[i]*10) / 10
}

// ---- minimal WebSocket client: handshake, read frames, answer ping, count messages
func wsHold(addr, path string, open, failed, msgs *int64, stop <-chan struct{}) {
	c, err := net.DialTimeout("tcp", addr, 20*time.Second)
	if err != nil {
		atomic.AddInt64(failed, 1)
		return
	}
	defer c.Close()
	k := make([]byte, 16)
	rand.Read(k)
	key := base64.StdEncoding.EncodeToString(k)
	fmt.Fprintf(c, "GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n", path, addr, key)
	br := bufio.NewReader(c)
	line, err := br.ReadString('\n')
	if err != nil || !strings.Contains(line, "101") {
		atomic.AddInt64(failed, 1)
		return
	}
	for {
		l, err := br.ReadString('\n')
		if err != nil {
			atomic.AddInt64(failed, 1)
			return
		}
		if l == "\r\n" {
			break
		}
	}
	atomic.AddInt64(open, 1)
	defer atomic.AddInt64(open, -1)
	go func() { <-stop; c.Close() }()
	var wmu sync.Mutex
	send := func(op byte, payload []byte) {
		wmu.Lock()
		defer wmu.Unlock()
		h := []byte{0x80 | op, 0x80 | byte(len(payload))}
		m := make([]byte, 4)
		rand.Read(m)
		buf := append(h, m...)
		for i, b := range payload {
			buf = append(buf, b^m[i%4])
		}
		c.Write(buf)
	}
	for {
		hdr := make([]byte, 2)
		if _, err := io.ReadFull(br, hdr); err != nil {
			return
		}
		op := hdr[0] & 0x0f
		n := uint64(hdr[1] & 0x7f)
		if n == 126 {
			b := make([]byte, 2)
			io.ReadFull(br, b)
			n = uint64(binary.BigEndian.Uint16(b))
		} else if n == 127 {
			b := make([]byte, 8)
			io.ReadFull(br, b)
			n = binary.BigEndian.Uint64(b)
		}
		payload := make([]byte, n)
		if _, err := io.ReadFull(br, payload); err != nil {
			return
		}
		switch op {
		case 9:
			send(10, payload)
		case 8:
			return
		case 1, 2:
			atomic.AddInt64(msgs, 1)
		}
	}
}

func backendPid() int {
	ds, _ := os.ReadDir("/proc")
	for _, d := range ds {
		if pid, err := strconv.Atoi(d.Name()); err == nil {
			b, err := os.ReadFile("/proc/" + d.Name() + "/cmdline")
			if err == nil && bytes.Contains(b, []byte("uvicorn")) && bytes.Contains(b, []byte("main:app")) {
				return pid
			}
		}
	}
	return 0
}

func cpuTicks(pid int) int64 {
	b, err := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
	if err != nil {
		return 0
	}
	f := strings.Fields(string(b[bytes.LastIndexByte(b, ')')+1:]))
	u, _ := strconv.ParseInt(f[11], 10, 64)
	s, _ := strconv.ParseInt(f[12], 10, 64)
	return u + s
}

func rssMB(pid int) float64 {
	b, _ := os.ReadFile(fmt.Sprintf("/proc/%d/status", pid))
	for _, l := range strings.Split(string(b), "\n") {
		if strings.HasPrefix(l, "VmRSS") {
			v, _ := strconv.ParseFloat(strings.Fields(l)[1], 64)
			return v / 1024
		}
	}
	return 0
}

func main() {
	users := flag.Int("users", 1000, "virtual users")
	accounts := flag.Int("accounts", 200, "accounts lt_0001.. to sign in")
	secs := flag.Float64("seconds", 60, "measured seconds")
	ramp := flag.Float64("ramp", 30, "seconds over which users arrive")
	think := flag.Float64("think", 2.5, "mean seconds between a user's requests")
	base := flag.String("base", "http://127.0.0.1:8000", "backend base URL")
	noWS := flag.Bool("no-ws", false, "do not hold WebSockets")
	out := flag.String("out", "/tmp/goload_result.json", "JSON result")
	flag.Parse()
	u, _ := url.Parse(*base)
	tr := &http.Transport{MaxIdleConns: 20000, MaxIdleConnsPerHost: 20000, MaxConnsPerHost: 0, IdleConnTimeout: 90 * time.Second}
	cli := &http.Client{Transport: tr, Timeout: 60 * time.Second}

	accts := make([]acct, 0, *accounts)
	var amu sync.Mutex
	sem := make(chan struct{}, 6)
	var wg sync.WaitGroup
	t0 := time.Now()
	for i := 1; i <= *accounts; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			body, _ := json.Marshal(map[string]string{"username": fmt.Sprintf("lt_%04d", i), "password": "Load#Test2026xx"})
			r, err := cli.Post(*base+"/api/auth/login", "application/json", bytes.NewReader(body))
			if err != nil {
				return
			}
			defer r.Body.Close()
			var d struct {
				Tok  string `json:"access_token"`
				User struct {
					ID int `json:"id"`
				} `json:"user"`
				UID int `json:"user_id"`
			}
			if r.StatusCode == 200 && json.NewDecoder(r.Body).Decode(&d) == nil {
				id := d.User.ID
				if id == 0 {
					id = d.UID
				}
				amu.Lock()
				accts = append(accts, acct{d.Tok, id})
				amu.Unlock()
			}
		}(i)
	}
	wg.Wait()
	fmt.Printf("signed in %d/%d accounts in %.1f s\n", len(accts), *accounts, time.Since(t0).Seconds())
	if len(accts) == 0 {
		os.Exit(1)
	}
	weights := 0
	for _, m := range mix {
		weights += m.w
	}
	st := &stats{lat: map[string][]float64{}, status: map[int]int{}, errs: map[string]int{}}
	var wsOpen, wsFailed, wsMsgs int64
	stopWS := make(chan struct{})
	start := time.Now()
	measureFrom := start.Add(time.Duration(*ramp * float64(time.Second)))
	end := measureFrom.Add(time.Duration(*secs * float64(time.Second)))
	for k := 0; k < *users; k++ {
		wg.Add(1)
		go func(k int) {
			defer wg.Done()
			rnd := mrand.New(mrand.NewSource(int64(k) + time.Now().UnixNano()))
			time.Sleep(time.Duration(rnd.Float64() * *ramp * float64(time.Second)))
			a := accts[k%len(accts)]
			auth := "Bearer " + a.tok
			if !*noWS && a.uid != 0 {
				req, _ := http.NewRequest("POST", *base+"/api/auth/ws-ticket", nil)
				req.Header.Set("Authorization", auth)
				if r, err := cli.Do(req); err == nil {
					var t struct {
						Ticket string `json:"ticket"`
					}
					json.NewDecoder(r.Body).Decode(&t)
					r.Body.Close()
					if t.Ticket != "" {
						go wsHold(u.Host, fmt.Sprintf("/ws/%d?ticket=%s", a.uid, url.QueryEscape(t.Ticket)), &wsOpen, &wsFailed, &wsMsgs, stopWS)
					} else {
						atomic.AddInt64(&wsFailed, 1)
					}
				} else {
					atomic.AddInt64(&wsFailed, 1)
				}
			}
			for time.Now().Before(end) {
				time.Sleep(time.Duration(rnd.ExpFloat64() * *think * float64(time.Second)))
				x := rnd.Intn(weights)
				var e ep
				for _, m := range mix {
					if x < m.w {
						e = m
						break
					}
					x -= m.w
				}
				req, _ := http.NewRequest(e.method, *base+e.path, nil)
				req.Header.Set("Authorization", auth)
				s := time.Now()
				r, err := cli.Do(req)
				d := time.Since(s)
				code := 0
				if err == nil {
					io.Copy(io.Discard, r.Body)
					r.Body.Close()
					code = r.StatusCode
				}
				if time.Now().After(measureFrom) {
					st.add(e.path, d, code, err)
				}
			}
		}(k)
	}
	pid := backendPid()
	type sample struct{ cpu, rss, health float64; ws int64 }
	var samples []sample
	done := make(chan struct{})
	go func() {
		time.Sleep(time.Until(measureFrom))
		last, lt := cpuTicks(pid), time.Now()
		for time.Now().Before(end) {
			time.Sleep(2 * time.Second)
			c, t := cpuTicks(pid), time.Now()
			hs := time.Now()
			if r, err := cli.Get(*base + "/health"); err == nil {
				io.Copy(io.Discard, r.Body)
				r.Body.Close()
			}
			samples = append(samples, sample{float64(c-last) / 100 / t.Sub(lt).Seconds() * 100, rssMB(pid), float64(time.Since(hs).Microseconds()) / 1000, atomic.LoadInt64(&wsOpen)})
			last, lt = c, t
		}
		close(done)
	}()
	wg.Wait()
	<-done
	close(stopWS)
	var all []float64
	nerr := 0
	for _, v := range st.lat {
		all = append(all, v...)
	}
	for _, v := range st.errs {
		nerr += v
	}
	cpuAvg, cpuMax, rssMax, peak := 0.0, 0.0, 0.0, int64(0)
	var hs []float64
	for _, s := range samples {
		cpuAvg += s.cpu / float64(len(samples))
		cpuMax = math.Max(cpuMax, s.cpu)
		rssMax = math.Max(rssMax, s.rss)
		hs = append(hs, s.health)
		if s.ws > peak {
			peak = s.ws
		}
	}
	per := map[string]map[string]float64{}
	for p, v := range st.lat {
		per[p] = map[string]float64{"n": float64(len(v)), "p50_ms": pct(v, 50), "p95_ms": pct(v, 95), "p99_ms": pct(v, 99)}
	}
	res := map[string]any{
		"generator": "goload", "users": *users, "accounts": len(accts), "seconds": *secs, "think_s": *think,
		"requests": len(all) + nerr, "rps": math.Round(float64(len(all)+nerr) / *secs * 10) / 10,
		"error_rate_pct": math.Round(100*float64(nerr)/math.Max(1, float64(len(all)+nerr))*1000) / 1000,
		"p50_ms": pct(all, 50), "p95_ms": pct(all, 95), "p99_ms": pct(all, 99), "max_ms": pct(all, 100),
		"status": st.status, "errors": st.errs,
		"ws": map[string]any{"peak_open": peak, "failed": wsFailed, "messages": wsMsgs},
		"backend": map[string]any{"cpu_avg_pct": math.Round(cpuAvg*10) / 10, "cpu_max_pct": math.Round(cpuMax*10) / 10, "rss_max_mb": math.Round(rssMax*10) / 10, "health_p95_ms": pct(hs, 95)},
		"per_endpoint": per,
	}
	b, _ := json.MarshalIndent(res, "", " ")
	os.WriteFile(*out, b, 0o644)
	short := map[string]any{}
	for k, v := range res {
		if k != "per_endpoint" && k != "status" {
			short[k] = v
		}
	}
	sb, _ := json.MarshalIndent(short, "", " ")
	fmt.Println(string(sb))
	keys := make([]string, 0, len(per))
	for k := range per {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool { return per[keys[i]]["p95_ms"] > per[keys[j]]["p95_ms"] })
	for _, k := range keys {
		v := per[k]
		fmt.Printf("  %7.0f  p50 %7.1f ms  p95 %7.1f ms  p99 %7.1f ms  %s\n", v["n"], v["p50_ms"], v["p95_ms"], v["p99_ms"], k)
	}
}
