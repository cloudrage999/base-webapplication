package main

import (
	"encoding/binary"
	"fmt"
	"io"
	"net"
	"sync"
	"testing"
	"time"

	"marketsim/hubd/internal/hubsim"
)

// fakeRespd speaks respd's wire protocol. It "broadcasts" every item whose message type is not 0172.
type fakeRespd struct {
	ln   net.Listener
	mu   sync.Mutex
	reqs [][]pitem
	pre  string
	ttl  uint32
}

func startFakeRespd(t *testing.T) *fakeRespd {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	f := &fakeRespd{ln: ln}
	t.Cleanup(func() { ln.Close() })
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go f.serve(c)
		}
	}()
	return f
}

func (f *fakeRespd) serve(c net.Conn) {
	defer c.Close()
	for {
		var h [4]byte
		if _, err := io.ReadFull(c, h[:]); err != nil {
			return
		}
		p := make([]byte, binary.BigEndian.Uint32(h[:]))
		if _, err := io.ReadFull(c, p); err != nil {
			return
		}
		o := 1
		u16 := func() int { v := int(binary.BigEndian.Uint16(p[o:])); o += 2; return v }
		u32 := func() int { v := int(binary.BigEndian.Uint32(p[o:])); o += 4; return v }
		str := func(n int) string { s := string(p[o : o+n]); o += n; return s }
		prefix := str(u16())
		_ = str(u16())
		ttl := u32()
		nl := int(p[o])
		o++
		_ = str(nl)
		n := u32()
		items := make([]pitem, n)
		for i := range items {
			l := int(p[o])
			o++
			nid := str(l)
			l = int(p[o])
			o++
			mt := str(l)
			items[i] = pitem{nid, mt, str(u32())}
		}
		f.mu.Lock()
		f.reqs = append(f.reqs, items)
		f.pre, f.ttl = prefix, uint32(ttl)
		f.mu.Unlock()
		var keep []uint32
		for i, it := range items {
			if it.mt != "0172" {
				keep = append(keep, uint32(i))
			}
		}
		out := []byte{0}
		out = binary.BigEndian.AppendUint32(out, uint32(len(keep)))
		for _, k := range keep {
			out = binary.BigEndian.AppendUint32(out, k)
		}
		c.Write(binary.BigEndian.AppendUint32(nil, uint32(len(out))))
		c.Write(out)
	}
}

func (f *fakeRespd) total() (n int) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, r := range f.reqs {
		n += len(r)
	}
	return
}

func openRecv(t *testing.T, e *tenv, hub *hubsim.Hub) {
	code, out := e.do(t, "POST", "/v1/sessions", SessionSpec{ID: "r", Owner: "o", Role: "receiver", Addr: hub.Addr(), Username: "U", Password: "p"}, "")
	if code != 201 {
		t.Fatalf("open %d %v", code, out)
	}
}

func readAll(t *testing.T, e *tenv, want int) []any {
	var got []any
	var after float64
	waitFor(t, fmt.Sprintf("%d responses in ring", want), func() bool {
		_, o := e.do(t, "GET", fmt.Sprintf("/v1/sessions/r/responses?after=%d", int64(after)), nil, "")
		got = append(got, o["responses"].([]any)...)
		after = o["last"].(float64)
		return len(got) >= want
	})
	return got
}

func TestPushGatesBatchesAndForwardsOnlyBroadcastable(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeFeed)
	defer hub.Close()
	rd := startFakeRespd(t)
	e := setup(t, "")
	e.m.EnablePush(rd.ln.Addr().String(), time.Second)
	openRecv(t, e, hub)
	code, out := e.do(t, "POST", "/v1/sessions/r/push", PushConfig{Prefix: "order_data:7:h1:", Stats: "session_stats:7:h1", TTL: 3600, StartCounter: 100}, "")
	if code != 200 || out["active"] != true {
		t.Fatalf("push cfg %d %v", code, out)
	}
	hub.Push("000001", []byte("0000000000000050"+"0105x"))     // backlog (< 100): gated out
	hub.Push("000002", []byte("0000000000000150"+"0105x"))     // forwarded
	hub.Push("000003", []byte("0000000000000151"+"0172x"))     // respd keeps it silent
	hub.Push("000004", []byte("SYSTEM         "+"  "+"0181x")) // not an order
	hub.Push("000005", []byte("0000000000000152"+"0105y"))     // forwarded
	got := readAll(t, e, 2)
	if len(got) != 2 {
		t.Fatalf("got %d", len(got))
	}
	for i, id := range []string{"0000000000000150", "0000000000000152"} {
		r := got[i].(map[string]any)
		if r["order_id"] != id || r["processed"] != true || r["message_type"] != "0105" {
			t.Fatalf("response %d: %v", i, r)
		}
	}
	waitFor(t, "respd saw 3 items", func() bool { return rd.total() == 3 })
	rd.mu.Lock()
	if rd.pre != "order_data:7:h1:" || rd.ttl != 3600 {
		t.Fatalf("config not passed: %q %d", rd.pre, rd.ttl)
	}
	rd.mu.Unlock()
	_, v := e.do(t, "GET", "/v1/sessions/r", nil, "")
	p := v["push"].(map[string]any)
	if p["gated_out"].(float64) != 1 || p["non_order"].(float64) != 1 || p["forwarded"].(float64) != 2 || p["lost"].(float64) != 0 {
		t.Fatalf("push stats %v", p)
	}
}

func TestPushPassesThroughWithoutConfigOrWhenRespdIsDown(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeFeed)
	defer hub.Close()
	e := setup(t, "")
	e.m.EnablePush("127.0.0.1:1", time.Hour) // nothing listens there
	openRecv(t, e, hub)
	hub.Push("000001", []byte("0000000000000001"+"0105x")) // no config yet: raw
	got := readAll(t, e, 1)
	if got[0].(map[string]any)["processed"] != nil {
		t.Fatalf("must not be flagged processed: %v", got[0])
	}
	e.do(t, "POST", "/v1/sessions/r/push", PushConfig{Prefix: "p:", Stats: "s", TTL: 60, StartCounter: 1}, "")
	hub.Push("000002", []byte("0000000000000002"+"0105x")) // respd down: connect fails, nothing sent -> raw
	hub.Push("000003", []byte("0000000000000003"+"0105x")) // breaker open: raw
	got = readAll(t, e, 2)
	for _, g := range got {
		if g.(map[string]any)["processed"] != nil {
			t.Fatalf("fallback must stay unprocessed: %v", g)
		}
	}
}

func TestPushDisabledWithoutRespdAddr(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeFeed)
	defer hub.Close()
	e := setup(t, "")
	openRecv(t, e, hub)
	_, out := e.do(t, "POST", "/v1/sessions/r/push", PushConfig{Prefix: "p:", Stats: "s", TTL: 60}, "")
	if out["active"] != false {
		t.Fatalf("%v", out)
	}
}

func TestClearPushReturnsToPassthrough(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeFeed)
	defer hub.Close()
	rd := startFakeRespd(t)
	e := setup(t, "")
	e.m.EnablePush(rd.ln.Addr().String(), time.Second)
	openRecv(t, e, hub)
	e.do(t, "POST", "/v1/sessions/r/push", PushConfig{Prefix: "p:", Stats: "s", TTL: 60, StartCounter: 1}, "")
	hub.Push("000001", []byte("0000000000000001"+"0105x"))
	readAll(t, e, 1)
	if code, _ := e.do(t, "DELETE", "/v1/sessions/r/push", nil, ""); code != 200 {
		t.Fatal(code)
	}
	hub.Push("000002", []byte("0000000000000002"+"0172x")) // respd would silence 0172; passthrough must keep it
	got := readAll(t, e, 2)
	last := got[1].(map[string]any)
	if last["message_type"] != "0172" || last["processed"] != nil {
		t.Fatalf("%v", last)
	}
}
