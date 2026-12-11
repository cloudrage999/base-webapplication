package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"

	"marketsim/hubd/mmtp"
)

const maxBody = 64 << 20

type API struct {
	m     *Manager
	token string // bearer token; empty = no auth (only allowed on loopback, enforced in main)
	start time.Time
}

func (a *API) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { writeJSON(w, 200, map[string]any{"ok": true}) })
	mux.HandleFunc("GET /metrics", a.metrics)
	mux.HandleFunc("POST /v1/sessions", a.auth(a.open))
	mux.HandleFunc("GET /v1/sessions", a.auth(a.list))
	mux.HandleFunc("GET /v1/sessions/{id}", a.auth(a.get))
	mux.HandleFunc("DELETE /v1/sessions/{id}", a.auth(a.closeOne))
	mux.HandleFunc("DELETE /v1/owners/{owner}/sessions", a.auth(a.closeOwner))
	mux.HandleFunc("POST /v1/sessions/{id}/orders", a.auth(a.orders))
	mux.HandleFunc("POST /v1/sessions/{id}/raw", a.auth(a.raw))
	mux.HandleFunc("GET /v1/sessions/{id}/responses", a.auth(a.responses))
	mux.HandleFunc("POST /v1/sessions/{id}/push", a.auth(a.setPush))
	mux.HandleFunc("DELETE /v1/sessions/{id}/push", a.auth(a.clearPush))
	mux.HandleFunc("GET /v1/sessions/{id}/events", a.auth(a.events))
	mux.HandleFunc("POST /v1/sessions/{id}/fault", a.auth(a.fault))
	mux.HandleFunc("GET /v1/faults", a.auth(a.faults))
	mux.HandleFunc("GET /v1/explain", a.auth(a.explain))
	return mux
}

func (a *API) auth(h http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if a.token != "" {
			got := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
			if subtle.ConstantTimeCompare([]byte(got), []byte(a.token)) != 1 {
				writeJSON(w, 401, map[string]any{"error": "unauthorized"})
				return
			}
		}
		h(w, r)
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}

func fail(w http.ResponseWriter, code int, err error) {
	writeJSON(w, code, map[string]any{"error": err.Error()})
}

type sessionView struct {
	ID        string      `json:"id"`
	Owner     string      `json:"owner"`
	Role      string      `json:"role"`
	Addr      string      `json:"addr"`
	UpSeconds float64     `json:"up_seconds"`
	LastError string      `json:"last_error,omitempty"`
	Stats     mmtp.Stats  `json:"stats"`
	Ring      *ringStatus `json:"ring,omitempty"`
	Push      *pushView   `json:"push,omitempty"`
}

type pushView struct {
	Configured  bool  `json:"configured"`
	Batches     int64 `json:"batches"`
	Items       int64 `json:"items"`
	Forwarded   int64 `json:"forwarded"`
	GatedOut    int64 `json:"gated_out"`
	NonOrder    int64 `json:"non_order"`
	Passthrough int64 `json:"passthrough"`
	Errors      int64 `json:"errors"`
	Lost        int64 `json:"lost"`
}

type ringStatus struct {
	Head    uint64 `json:"head"`
	Dropped uint64 `json:"dropped"`
	Depth   int    `json:"depth"`
}

func view(e *entry) sessionView {
	v := sessionView{ID: e.spec.ID, Owner: e.spec.Owner, Role: e.spec.Role, Addr: e.spec.Addr,
		UpSeconds: time.Since(e.started).Seconds(), Stats: e.sess.Snapshot()}
	v.LastError, _ = e.lastErr.Load().(string)
	if e.ring != nil {
		h, d, n := e.ring.Stats()
		v.Ring = &ringStatus{h, d, n}
		ps := &e.pstats
		v.Push = &pushView{e.push.Load() != nil, ps.batches.Load(), ps.items.Load(), ps.forwarded.Load(),
			ps.gatedOut.Load(), ps.nonOrder.Load(), ps.passthrough.Load(), ps.errors.Load(), ps.lost.Load()}
	}
	return v
}

func (a *API) open(w http.ResponseWriter, r *http.Request) {
	var spec SessionSpec
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&spec); err != nil {
		fail(w, 400, err)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
	defer cancel()
	e, err := a.m.Open(ctx, spec)
	switch {
	case errors.Is(err, ErrExists):
		fail(w, 409, err)
	case errors.Is(err, mmtp.ErrFaultsDisabled):
		fail(w, 403, err)
	case err != nil:
		// the hub refusing us / unreachable is a gateway problem, bad input is the caller's
		code := 502
		if strings.HasPrefix(err.Error(), "id and addr") || strings.HasPrefix(err.Error(), "role must") {
			code = 400
		}
		out := map[string]any{"error": err.Error()}
		var oe *OpenError
		if errors.As(err, &oe) {
			out["events"] = oe.Events // the refusal, explained, even though the session is gone
		}
		writeJSON(w, code, out)
	default:
		writeJSON(w, 201, view(e))
	}
}

func (a *API) list(w http.ResponseWriter, r *http.Request) {
	owner := r.URL.Query().Get("owner")
	var out []sessionView
	for _, e := range a.m.List() {
		if owner == "" || e.spec.Owner == owner {
			out = append(out, view(e))
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	writeJSON(w, 200, map[string]any{"sessions": out})
}

func (a *API) get(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	writeJSON(w, 200, view(e))
}

func (a *API) closeOne(w http.ResponseWriter, r *http.Request) {
	if err := a.m.Close(r.PathValue("id")); err != nil {
		fail(w, 404, err)
		return
	}
	writeJSON(w, 200, map[string]any{"closed": 1})
}

func (a *API) closeOwner(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{"closed": a.m.CloseOwner(r.PathValue("owner"))})
}

// ---- orders ----------------------------------------------------------------------------------

type orderIn struct {
	OrderID string `json:"order_id"`
	AppData string `json:"app_data"`
	Size    int    `json:"size"` // final app-data size (the caller resolves it per message type); 0 = as given
}

type orderOut struct {
	OK     bool   `json:"ok"`
	Broker string `json:"broker,omitempty"`
	Error  string `json:"error,omitempty"`
}

// buildApp mirrors DynamicMMTPSender.send_orders_batch: the first 16 chars become the order id, the rest is
// padded/truncated to the target size, non-ASCII becomes '?'.
func buildApp(o orderIn) ([]byte, error) {
	if len(o.OrderID) != 16 {
		return nil, errors.New("order_id must be exactly 16 characters")
	}
	app := []rune(o.AppData)
	target := o.Size
	if target <= 0 {
		target = len(app)
		if target < 16 {
			target = 16
		}
	}
	if target > mmtp.AppMax {
		return nil, fmt.Errorf("app_data exceeds the MMTP limit of %d bytes", mmtp.AppMax)
	}
	full := make([]byte, target)
	for i := range full {
		full[i] = ' '
	}
	copy(full, o.OrderID)
	for i := 16; i < target && i < len(app); i++ {
		if app[i] > 127 || app[i] < 0 {
			full[i] = '?' // Python: encode("ascii", errors="replace")
		} else {
			full[i] = byte(app[i])
		}
	}
	return full, nil
}

func (a *API) orders(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	if e.spec.Role != "sender" {
		fail(w, 400, errors.New("not a sender session"))
		return
	}
	var req struct {
		Orders    []orderIn `json:"orders"`
		TimeoutMs int       `json:"timeout_ms"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxBody)).Decode(&req); err != nil {
		fail(w, 400, err)
		return
	}
	results := make([]orderOut, len(req.Orders))
	var batch []mmtp.Order
	var idx []int
	e.sendMu.Lock()
	defer e.sendMu.Unlock()
	for i, o := range req.Orders {
		app, err := buildApp(o)
		if err != nil {
			results[i] = orderOut{Error: err.Error()}
			continue
		}
		broker := mmtp.BrokerFromApp(app)
		c := e.counter.Add(1)
		c = (c-1)%999999 + 1
		admin, _ := mmtp.M0Admin(int(c), sendTime(time.Now()), broker)
		batch = append(batch, mmtp.Order{Admin: admin, App: app})
		idx = append(idx, i)
		results[i].Broker = broker
	}
	to := time.Duration(req.TimeoutMs) * time.Millisecond
	if to <= 0 {
		to = 30 * time.Second
	}
	if to > 5*time.Minute {
		to = 5 * time.Minute
	}
	ctx, cancel := context.WithTimeout(r.Context(), to)
	defer cancel()
	sent, serr := e.sess.SendAll(ctx, batch)
	for k, i := range idx {
		if k < sent {
			results[i].OK = true
		} else {
			results[i].Broker = ""
			results[i].Error = "not sent"
		}
	}
	resp := map[string]any{"sent": sent, "results": results}
	code := 200
	if serr != nil {
		resp["error"] = serr.Error()
		if errors.Is(serr, mmtp.ErrNotReady) || errors.Is(serr, mmtp.ErrClosed) {
			code = 409
		}
	}
	writeJSON(w, code, resp)
}

// ---- raw messages: caller-built admin data + body, no order semantics --------------------------------------------

// rawIn is one message exactly as the caller wants it on the wire. The admin block may contain two marker runs that hubd fills in
// per message (so the message-id counter stays ONE sequence per session): 24 x 0x01 -> the 24-char message id, 12 x 0x02 -> MMDDHHmmsscc.
type rawIn struct {
	Admin    string `json:"admin"`
	AdminHex string `json:"admin_hex"` // binary admin data (B1..B5, RR): hex of the exact bytes; wins over Admin when present
	AppData  string `json:"app_data"`
}

var (
	markMsgID = []byte(strings.Repeat("\x01", mmtp.MsgIDLen))
	markTime  = []byte(strings.Repeat("\x02", 12))
)

// buildRaw validates one raw message and resolves its markers. ASCII only (anything else becomes '?', like the order path).
func buildRaw(m rawIn, counter int, now time.Time) (admin, app []byte, err error) {
	var hexAdmin []byte
	if m.AdminHex != "" {
		b, herr := hex.DecodeString(m.AdminHex)
		if herr != nil {
			return nil, nil, fmt.Errorf("admin_hex is not valid hex: %v", herr)
		}
		hexAdmin = b
	}
	if (len(hexAdmin) == 0 && len(m.Admin) == 0) || len(m.Admin) > mmtp.AdminMax || len(hexAdmin) > mmtp.AdminMax {
		return nil, nil, fmt.Errorf("admin data must be 1..%d bytes", mmtp.AdminMax)
	}
	if len(m.AppData) > mmtp.AppMax {
		return nil, nil, fmt.Errorf("app_data exceeds the MMTP limit of %d bytes", mmtp.AppMax)
	}
	asc := func(s string) []byte {
		out := make([]byte, 0, len(s))
		for _, r := range s {
			if r > 127 {
				out = append(out, '?')
			} else {
				out = append(out, byte(r))
			}
		}
		return out
	}
	admin = asc(m.Admin)
	if hexAdmin != nil {
		admin = hexAdmin
	}
	if bytes.Contains(admin, markMsgID) {
		id := mmtp.PadRight(string(digits6(counter)), mmtp.MsgIDLen)
		admin = bytes.ReplaceAll(admin, markMsgID, []byte(id))
	}
	if bytes.Contains(admin, markTime) {
		admin = bytes.ReplaceAll(admin, markTime, []byte(sendTime(now)))
	}
	return admin, asc(m.AppData), nil
}

func digits6(c int) []byte { return []byte(fmt.Sprintf("%06d", c)) }

func (a *API) raw(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	if e.spec.Role != "sender" {
		fail(w, 400, errors.New("not a sender session"))
		return
	}
	var req struct {
		Messages  []rawIn `json:"messages"`
		TimeoutMs int     `json:"timeout_ms"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxBody)).Decode(&req); err != nil {
		fail(w, 400, err)
		return
	}
	results := make([]orderOut, len(req.Messages))
	var batch []mmtp.Order
	var idx []int
	e.sendMu.Lock()
	defer e.sendMu.Unlock()
	for i, m := range req.Messages {
		c := e.counter.Add(1)
		c = (c-1)%999999 + 1
		admin, app, err := buildRaw(m, int(c), time.Now())
		if err != nil {
			results[i] = orderOut{Error: err.Error()}
			continue
		}
		batch = append(batch, mmtp.Order{Admin: admin, App: app})
		idx = append(idx, i)
	}
	to := time.Duration(req.TimeoutMs) * time.Millisecond
	if to <= 0 {
		to = 30 * time.Second
	}
	if to > 5*time.Minute {
		to = 5 * time.Minute
	}
	ctx, cancel := context.WithTimeout(r.Context(), to)
	defer cancel()
	sent, serr := e.sess.SendAll(ctx, batch)
	for k, i := range idx {
		if k < sent {
			results[i].OK = true
		} else {
			results[i].Error = "not sent"
		}
	}
	resp := map[string]any{"sent": sent, "results": results}
	code := 200
	if serr != nil {
		resp["error"] = serr.Error()
		if errors.Is(serr, mmtp.ErrNotReady) || errors.Is(serr, mmtp.ErrClosed) {
			code = 409
		}
	}
	writeJSON(w, code, resp)
}

func sendTime(t time.Time) string {
	return fmt.Sprintf("%02d%02d%02d%02d%02d%02d", int(t.Month()), t.Day(), t.Hour(), t.Minute(), t.Second(), t.Nanosecond()/10_000_000)
}

// ---- responses (long poll) ---------------------------------------------------------------------

func (a *API) responses(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	if e.ring == nil {
		fail(w, 400, errors.New("not a receiver session"))
		return
	}
	q := r.URL.Query()
	after, _ := strconv.ParseUint(q.Get("after"), 10, 64)
	max, _ := strconv.Atoi(q.Get("max"))
	if max <= 0 || max > 20000 {
		max = 5000
	}
	wait, _ := time.ParseDuration(q.Get("wait"))
	if wait > 30*time.Second {
		wait = 30 * time.Second
	}
	if wait > 0 {
		e.ring.Wait(after, wait)
	}
	out, last, dropped := e.ring.Read(after, max)
	if out == nil {
		out = []Response{}
	}
	select {
	case <-e.sess.Done():
		writeJSON(w, 200, map[string]any{"responses": out, "last": last, "dropped": dropped, "closed": true, "error": e.lastErr.Load()})
	default:
		writeJSON(w, 200, map[string]any{"responses": out, "last": last, "dropped": dropped, "closed": false})
	}
}

// ---- push config -------------------------------------------------------------------------------

// setPush: the backend tells hubd where this receiver's orders live in Redis and which responses are
// backlog. Returns {"active": bool}: false when hubd has no RESPD_ADDR, i.e. the backend keeps processing.
func (a *API) setPush(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	if e.ring == nil {
		fail(w, 400, errors.New("not a receiver session"))
		return
	}
	var c PushConfig
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<16)).Decode(&c); err != nil {
		fail(w, 400, err)
		return
	}
	if c.Prefix == "" || c.Stats == "" || c.TTL <= 0 || len(c.Prefix) > 65535 || len(c.Stats) > 65535 {
		fail(w, 400, errors.New("prefix, stats and ttl are required"))
		return
	}
	if a.m.respd == nil {
		writeJSON(w, 200, map[string]any{"active": false})
		return
	}
	e.push.Store(&c)
	writeJSON(w, 200, map[string]any{"active": true})
}

// clearPush stops hubd from pre-applying responses for this session: from now on every response is handed to
// the backend raw (used while a Design Scenarios run records unmodified evidence).
func (a *API) clearPush(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	e.push.Store(nil)
	writeJSON(w, 200, map[string]any{"active": false})
}

// ---- metrics -----------------------------------------------------------------------------------

func (a *API) metrics(w http.ResponseWriter, r *http.Request) {
	var b strings.Builder
	g := func(name, help string) { fmt.Fprintf(&b, "# HELP %s %s\n# TYPE %s gauge\n", name, help, name) }
	c := func(name, help string) { fmt.Fprintf(&b, "# HELP %s %s\n# TYPE %s counter\n", name, help, name) }
	es := a.m.List()
	sort.Slice(es, func(i, j int) bool { return es[i].spec.ID < es[j].spec.ID })
	g("hubd_up_seconds", "hubd uptime")
	fmt.Fprintf(&b, "hubd_up_seconds %.0f\n", time.Since(a.start).Seconds())
	g("hubd_sessions", "sessions currently registered")
	fmt.Fprintf(&b, "hubd_sessions %d\n", len(es))
	type col struct {
		name, help string
		counter    bool
		val        func(v sessionView) float64
	}
	cols := []col{
		{"hubd_session_ready", "1 when the MMTP START handshake is complete", false, func(v sessionView) float64 { return b2f(v.Stats.Ready) }},
		{"hubd_messages_sent_total", "DATA-MSGs sent", true, func(v sessionView) float64 { return float64(v.Stats.Sent) }},
		{"hubd_messages_received_total", "DATA-MSGs received", true, func(v sessionView) float64 { return float64(v.Stats.Received) }},
		{"hubd_window_room", "free slots in the sender window", false, func(v sessionView) float64 { return float64(v.Stats.WindowRoom) }},
		{"hubd_sync_req_total", "SYNC-REQs sent", true, func(v sessionView) float64 { return float64(v.Stats.SyncReqSent) }},
		{"hubd_sync_rtt_ms_last", "last SYNC-REQ to SYNC-ACK round trip (ms)", false, func(v sessionView) float64 { return v.Stats.SyncRTTLastMs }},
		{"hubd_sync_rtt_ms_max", "max SYNC round trip (ms)", false, func(v sessionView) float64 { return v.Stats.SyncRTTMaxMs }},
		{"hubd_seq_gaps_total", "receiver sequence gaps (each triggers a START-REQ)", true, func(v sessionView) float64 { return float64(v.Stats.SeqGaps) }},
		{"hubd_err_ind_received_total", "ERR-IND frames received from the hub", true, func(v sessionView) float64 { return float64(v.Stats.ErrIndReceived) }},
		{"hubd_bytes_written_total", "bytes written to the hub", true, func(v sessionView) float64 { return float64(v.Stats.BytesWritten) }},
		{"hubd_bytes_read_total", "bytes read from the hub", true, func(v sessionView) float64 { return float64(v.Stats.BytesRead) }},
		{"hubd_ring_depth", "responses buffered for the consumer", false, func(v sessionView) float64 {
			if v.Ring != nil {
				return float64(v.Ring.Depth)
			}
			return 0
		}},
		{"hubd_ring_dropped_total", "responses lost because the consumer fell behind", true, func(v sessionView) float64 {
			if v.Ring != nil {
				return float64(v.Ring.Dropped)
			}
			return 0
		}},
	}
	pc := func(f func(v *pushView) int64) func(v sessionView) float64 {
		return func(v sessionView) float64 {
			if v.Push != nil {
				return float64(f(v.Push))
			}
			return 0
		}
	}
	cols = append(cols,
		col{"hubd_push_configured", "1 when hubd pushes this session's responses to respd", false, pc(func(p *pushView) int64 {
			if p.Configured {
				return 1
			}
			return 0
		})},
		col{"hubd_push_batches_total", "batches sent to respd", true, pc(func(p *pushView) int64 { return p.Batches })},
		col{"hubd_push_forwarded_total", "responses respd says must be broadcast (handed to the backend)", true, pc(func(p *pushView) int64 { return p.Forwarded })},
		col{"hubd_push_gated_out_total", "backlog responses dropped by the start_counter gate", true, pc(func(p *pushView) int64 { return p.GatedOut })},
		col{"hubd_push_passthrough_total", "responses handed to the backend unprocessed (no config / respd down)", true, pc(func(p *pushView) int64 { return p.Passthrough })},
		col{"hubd_push_errors_total", "respd calls that failed", true, pc(func(p *pushView) int64 { return p.Errors })},
		col{"hubd_push_lost_total", "responses lost to a respd failure after the request was sent", true, pc(func(p *pushView) int64 { return p.Lost })},
	)
	views := make([]sessionView, len(es))
	for i, e := range es {
		views[i] = view(e)
	}
	for _, cl := range cols {
		if cl.counter {
			c(cl.name, cl.help)
		} else {
			g(cl.name, cl.help)
		}
		for _, v := range views {
			fmt.Fprintf(&b, "%s{session=%q,role=%q,owner=%q} %g\n", cl.name, v.ID, v.Role, v.Owner, cl.val(v))
		}
	}
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
	w.Write([]byte(b.String()))
}

func b2f(b bool) float64 {
	if b {
		return 1
	}
	return 0
}
