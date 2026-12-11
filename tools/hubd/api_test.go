package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"marketsim/hubd/internal/hubsim"
)

type tenv struct {
	srv *httptest.Server
	m   *Manager
}

func setup(t *testing.T, token string) *tenv {
	m := NewManager(5000)
	api := &API{m: m, token: token, start: time.Now()}
	srv := httptest.NewServer(api.Handler())
	t.Cleanup(func() { m.CloseAll(); srv.Close() })
	return &tenv{srv, m}
}

func (e *tenv) do(t *testing.T, method, path string, body any, token string) (int, map[string]any) {
	t.Helper()
	var rd io.Reader
	if body != nil {
		b, _ := json.Marshal(body)
		rd = bytes.NewReader(b)
	}
	req, _ := http.NewRequest(method, e.srv.URL+path, rd)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out map[string]any
	json.NewDecoder(resp.Body).Decode(&out)
	return resp.StatusCode, out
}

func waitFor(t *testing.T, what string, f func() bool) {
	t.Helper()
	for i := 0; i < 500; i++ {
		if f() {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("timeout: %s", what)
}

func app(i int, typ string) string {
	return fmt.Sprintf("%016d%s", i, typ) + strings.Repeat("A", 207)
}

func TestBulkSendThousandsThroughTheAPI(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeConsume)
	hub.AckLatency = 2 * time.Millisecond
	defer hub.Close()
	e := setup(t, "")
	code, out := e.do(t, "POST", "/v1/sessions", SessionSpec{ID: "u7_h1_s", Owner: "user_7", Role: "sender", Addr: hub.Addr(), Username: "U7", Password: "pw", Window: 200}, "")
	if code != 201 {
		t.Fatalf("open: %d %v", code, out)
	}
	const n = 3000
	orders := make([]orderIn, n)
	for i := range orders {
		orders[i] = orderIn{OrderID: fmt.Sprintf("%016d", i+1), AppData: app(i+1, "0001"), Size: 227}
	}
	orders = append(orders, orderIn{OrderID: "short", AppData: "x"}) // invalid: rejected, others unaffected
	code, out = e.do(t, "POST", "/v1/sessions/u7_h1_s/orders", map[string]any{"orders": orders, "timeout_ms": 20000}, "")
	if code != 200 || int(out["sent"].(float64)) != n {
		t.Fatalf("send: %d sent=%v err=%v", code, out["sent"], out["error"])
	}
	res := out["results"].([]any)
	if len(res) != n+1 || res[0].(map[string]any)["ok"] != true || res[n].(map[string]any)["ok"] == true {
		t.Fatalf("per-order results wrong: first=%v last=%v", res[0], res[n])
	}
	waitFor(t, "hub receives 3000", func() bool { return hub.Count() == n })
	st := hub.Stat()
	if st.SeqErrors != 0 || st.MaxOutstanding > 200 {
		t.Fatalf("seq errors %d, max outstanding %d", st.SeqErrors, st.MaxOutstanding)
	}
	m := st.Received[0]
	if string(m.App[:16]) != fmt.Sprintf("%016d", 1) || len(m.App) != 227 || string(m.Admin[:2]) != "M0" || len(m.Admin) != 128 {
		t.Fatalf("wire message wrong: app %d bytes admin %q", len(m.App), m.Admin[:2])
	}
	if string(m.Admin[67:70]) != "AAA" {
		t.Fatalf("broker %q", m.Admin[67:70])
	}
	// metrics expose it
	resp, _ := http.Get(e.srv.URL + "/metrics")
	b, _ := io.ReadAll(resp.Body)
	if !strings.Contains(string(b), `hubd_messages_sent_total{session="u7_h1_s",role="sender",owner="user_7"} 3000`) {
		t.Fatalf("metrics:\n%s", b)
	}
}

func TestReceiverResponsesLongPollAndOverflow(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeFeed)
	defer hub.Close()
	e := setup(t, "")
	e.m.ringCap = 1000 // minimum the real daemon allows
	code, out := e.do(t, "POST", "/v1/sessions", SessionSpec{ID: "u7_h1_r", Owner: "user_7", Role: "receiver", Addr: hub.Addr(), Username: "U7", Password: "pw"}, "")
	if code != 201 {
		t.Fatalf("open: %d %v", code, out)
	}
	// long poll with nothing available returns empty after the wait
	t0 := time.Now()
	_, out = e.do(t, "GET", "/v1/sessions/u7_h1_r/responses?after=0&wait=200ms", nil, "")
	if len(out["responses"].([]any)) != 0 || time.Since(t0) < 150*time.Millisecond {
		t.Fatalf("expected an empty wait, got %v after %v", out, time.Since(t0))
	}
	// a push wakes a waiting poll immediately
	go func() {
		time.Sleep(50 * time.Millisecond)
		hub.Push("000001", []byte("0000000000000042"+"0172"+"payload"))
	}()
	t0 = time.Now()
	_, out = e.do(t, "GET", "/v1/sessions/u7_h1_r/responses?after=0&wait=5s", nil, "")
	rs := out["responses"].([]any)
	if len(rs) != 1 || time.Since(t0) > 2*time.Second {
		t.Fatalf("poll not woken: %v", out)
	}
	r0 := rs[0].(map[string]any)
	if r0["order_id"] != "0000000000000042" || r0["message_type"] != "0172" || r0["msg_id"] != "000001" || r0["seq"].(float64) != 1 {
		t.Fatalf("response fields: %v", r0)
	}
	// consumer falls behind: 1500 more, ring keeps the newest 1000, reports what it lost
	for i := 2; i <= 1501; i++ {
		hub.Push(fmt.Sprintf("%06d", i), []byte(fmt.Sprintf("%016d0105x", i)))
	}
	waitFor(t, "ring head 1501", func() bool {
		_, o := e.do(t, "GET", "/v1/sessions/u7_h1_r", nil, "")
		return o["ring"].(map[string]any)["head"].(float64) == 1501
	})
	_, out = e.do(t, "GET", "/v1/sessions/u7_h1_r/responses?after=1&max=5000", nil, "")
	got := out["responses"].([]any)
	if out["dropped"].(float64) != 500 || len(got) != 1000 || got[0].(map[string]any)["cursor"].(float64) != 502 {
		t.Fatalf("overflow accounting: dropped=%v n=%d first=%v", out["dropped"], len(got), got[0])
	}
	// reading on from `last` continues without loss
	_, out = e.do(t, "GET", "/v1/sessions/u7_h1_r/responses?after="+fmt.Sprint(int64(out["last"].(float64))), nil, "")
	if len(out["responses"].([]any)) != 0 || out["dropped"].(float64) != 0 {
		t.Fatalf("tail: %v", out)
	}
}

func TestAuthAndErrors(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeConsume)
	defer hub.Close()
	e := setup(t, "s3cret")
	if code, _ := e.do(t, "GET", "/v1/sessions", nil, ""); code != 401 {
		t.Fatalf("no token: %d", code)
	}
	if code, _ := e.do(t, "GET", "/v1/sessions", nil, "wrong"); code != 401 {
		t.Fatalf("bad token: %d", code)
	}
	if code, _ := e.do(t, "GET", "/healthz", nil, ""); code != 200 {
		t.Fatal("healthz must stay open")
	}
	spec := SessionSpec{ID: "a", Owner: "o", Role: "sender", Addr: hub.Addr(), Username: "U", Password: "p"}
	if code, o := e.do(t, "POST", "/v1/sessions", spec, "s3cret"); code != 201 {
		t.Fatalf("open %d %v", code, o)
	}
	if code, _ := e.do(t, "POST", "/v1/sessions", spec, "s3cret"); code != 409 {
		t.Fatalf("duplicate id: %d", code)
	}
	bad := spec
	bad.ID, bad.Role = "b", "banana"
	if code, _ := e.do(t, "POST", "/v1/sessions", bad, "s3cret"); code != 400 {
		t.Fatalf("bad role: %d", code)
	}
	dead := spec
	dead.ID, dead.Addr = "c", "127.0.0.1:1"
	if code, _ := e.do(t, "POST", "/v1/sessions", dead, "s3cret"); code != 502 {
		t.Fatalf("unreachable hub: %d", code)
	}
	if code, _ := e.do(t, "GET", "/v1/sessions/a/responses", nil, "s3cret"); code != 400 {
		t.Fatalf("responses on a sender: %d", code)
	}
	if code, _ := e.do(t, "POST", "/v1/sessions/zzz/orders", map[string]any{}, "s3cret"); code != 404 {
		t.Fatal("unknown session")
	}
	if code, o := e.do(t, "DELETE", "/v1/owners/o/sessions", nil, "s3cret"); code != 200 || o["closed"].(float64) != 1 {
		t.Fatalf("close owner: %d %v", code, o)
	}
	waitFor(t, "hub saw DCNX", func() bool { return hub.Stat().Dcnx })
	// a closed session can be reopened under the same id
	if code, _ := e.do(t, "POST", "/v1/sessions", spec, "s3cret"); code != 201 {
		t.Fatalf("reopen: %d", code)
	}
}

func TestBuildAppMatchesPythonSemantics(t *testing.T) {
	b, err := buildApp(orderIn{OrderID: "0000000000000007", AppData: "9999999999999999" + "0001" + "héllo", Size: 30})
	if err != nil || len(b) != 30 || string(b[:16]) != "0000000000000007" || string(b[16:20]) != "0001" || string(b[20:25]) != "h?llo" || b[29] != ' ' {
		t.Fatalf("%q %v", b, err)
	}
	if b, _ = buildApp(orderIn{OrderID: "0000000000000007", AppData: "x", Size: 0}); len(b) != 16 {
		t.Fatalf("minimum size: %d", len(b))
	}
	if _, err = buildApp(orderIn{OrderID: "0000000000000007", Size: 9501}); err == nil {
		t.Fatal("size limit")
	}
}

func TestBuildRawFillsMarkersAndKeepsEverythingElse(t *testing.T) {
	admin := "E0" + strings.Repeat("\x01", 24) + strings.Repeat("\x02", 12) + "ROUTE"
	a, app, err := buildRaw(rawIn{Admin: admin, AppData: "RLC-héllo"}, 7, time.Date(2026, 10, 22, 13, 5, 9, 120_000_000, time.UTC))
	if err != nil {
		t.Fatal(err)
	}
	if string(a) != "E0"+"000007"+strings.Repeat(" ", 18)+"102213050912"+"ROUTE" || string(app) != "RLC-h?llo" {
		t.Fatalf("%q %q", a, app)
	}
	if _, _, err = buildRaw(rawIn{Admin: ""}, 1, time.Now()); err == nil {
		t.Fatal("empty admin must be refused")
	}
	if _, _, err = buildRaw(rawIn{Admin: strings.Repeat("x", 257)}, 1, time.Now()); err == nil {
		t.Fatal("admin over 256 must be refused")
	}
}

func TestRawSendPutsExactAdminAndBodyOnTheWire(t *testing.T) {
	hub := hubsim.Start(hubsim.ModeConsume)
	defer hub.Close()
	e := setup(t, "")
	if code, out := e.do(t, "POST", "/v1/sessions", SessionSpec{ID: "raw1", Owner: "user_1", Role: "sender", Addr: hub.Addr(), Username: "U1", Password: "pw", Window: 50}, ""); code != 201 {
		t.Fatalf("open: %d %v", code, out)
	}
	admin := "E0" + strings.Repeat("\x01", 24) + strings.Repeat("\x02", 12) + "RC-RLC-5J"
	rlc := "1" + strings.Repeat("0", 30) + "5J"
	msgs := []rawIn{{Admin: admin, AppData: rlc}, {Admin: admin, AppData: rlc + "x"}, {Admin: "", AppData: "bad"}}
	code, out := e.do(t, "POST", "/v1/sessions/raw1/raw", map[string]any{"messages": msgs, "timeout_ms": 5000}, "")
	if code != 200 || int(out["sent"].(float64)) != 2 {
		t.Fatalf("send: %d %v", code, out)
	}
	waitFor(t, "hub receives 2", func() bool { return hub.Count() == 2 })
	m0, m1 := hub.Stat().Received[0], hub.Stat().Received[1]
	if string(m0.Admin[:2]) != "E0" || strings.TrimSpace(string(m0.Admin[2:26])) != "000001" || strings.TrimSpace(string(m1.Admin[2:26])) != "000002" ||
		string(m0.Admin[38:]) != "RC-RLC-5J" || string(m0.App) != rlc || len(m0.Admin) != 47 {
		t.Fatalf("wire: admin=%q app=%q", m0.Admin, m0.App)
	}
}

func TestBuildRawAdminHexKeepsBinaryBytes(t *testing.T) {
	a, _, err := buildRaw(rawIn{AdminHex: "4233" + "ff00fe", AppData: "x"}, 1, time.Now())
	if err != nil || len(a) != 5 || a[0] != 'B' || a[2] != 0xff || a[3] != 0x00 || a[4] != 0xfe {
		t.Fatalf("binary admin altered: %v %v", a, err)
	}
	if _, _, err = buildRaw(rawIn{AdminHex: "zz"}, 1, time.Now()); err == nil {
		t.Fatal("bad hex accepted")
	}
	if _, _, err = buildRaw(rawIn{AdminHex: strings.Repeat("00", 257)}, 1, time.Now()); err == nil {
		t.Fatal("oversize hex accepted")
	}
}
