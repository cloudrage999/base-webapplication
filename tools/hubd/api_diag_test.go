package main

import (
	"fmt"
	"strings"
	"testing"

	"marketsim/hubd/internal/hubsim"
)

func openSender(t *testing.T, e *tenv, h *hubsim.Hub, extra map[string]any) (int, map[string]any) {
	spec := map[string]any{"id": "s1", "owner": "user_1", "role": "sender", "addr": h.Addr(), "username": "SIM", "password": "pw", "window": 100}
	for k, v := range extra {
		spec[k] = v
	}
	return e.do(t, "POST", "/v1/sessions", spec, "")
}

func TestExplainEndpoint(t *testing.T) {
	e := setup(t, "")
	code, out := e.do(t, "GET", "/v1/explain?kind=conx_nack&code=3", nil, "")
	if code != 200 || out["name"] != "UNKNOWN_MEMBER" || out["hint"] == "" {
		t.Fatalf("%d %v", code, out)
	}
	if code, out = e.do(t, "GET", "/v1/explain?kind=conx_nack&code=77", nil, ""); code != 200 || out["name"] != "UNKNOWN" {
		t.Fatalf("%d %v", code, out)
	}
	if code, _ = e.do(t, "GET", "/v1/explain?kind=conx_nack&code=x", nil, ""); code != 400 {
		t.Fatalf("bad code %d", code)
	}
	code, all := e.do(t, "GET", "/v1/explain", nil, "")
	if code != 200 || len(all["dcnx"].([]any)) != 10 || len(all["conx_nack"].([]any)) != 7 {
		t.Fatalf("%d %v", code, all)
	}
}

func TestRefusalIsExplainedInTheOpenError(t *testing.T) {
	e := setup(t, "")
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	h.RejectConn, h.NackReason = true, 4
	code, out := openSender(t, e, h, nil)
	msg, _ := out["error"].(string)
	evs, _ := out["events"].([]any)
	if code != 502 || !strings.Contains(msg, "LAST_CONNECTION_TOO_RECENT") || len(evs) == 0 {
		t.Fatalf("%d %v", code, out)
	}
}

func TestEventsEndpointPollsFromHead(t *testing.T) {
	e := setup(t, "")
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	if code, out := openSender(t, e, h, nil); code != 201 {
		t.Fatalf("%d %v", code, out)
	}
	code, out := e.do(t, "GET", "/v1/sessions/s1/events", nil, "")
	evs := out["events"].([]any)
	if code != 200 || len(evs) < 2 {
		t.Fatalf("%d %v", code, out)
	}
	head := int(out["head"].(float64))
	_, out = e.do(t, "GET", fmt.Sprintf("/v1/sessions/s1/events?after=%d", head), nil, "")
	if len(out["events"].([]any)) != 0 {
		t.Fatalf("events after head: %v", out)
	}
	if code, _ = e.do(t, "GET", "/v1/sessions/nope/events", nil, ""); code != 404 {
		t.Fatalf("%d", code)
	}
}

func TestFaultEndpointNeedsBothSwitches(t *testing.T) {
	// daemon switch off: asking for faults at open is refused, and so is the fault call on a normal session
	e := setup(t, "")
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	if code, _ := openSender(t, e, h, map[string]any{"allow_faults": true}); code != 403 {
		t.Fatalf("open with allow_faults while the daemon forbids it: %d", code)
	}
	if code, _ := openSender(t, e, h, nil); code != 201 {
		t.Fatalf("plain open: %d", code)
	}
	if code, out := e.do(t, "POST", "/v1/sessions/s1/fault", map[string]any{"fault": "skip_seq"}, ""); code != 403 {
		t.Fatalf("daemon switch off: %d %v", code, out)
	}
	if _, cat := e.do(t, "GET", "/v1/faults", nil, ""); cat["enabled"] != false {
		t.Fatalf("catalog says enabled: %v", cat)
	}

	// daemon on, session did not ask: refused
	e2 := setup(t, "")
	e2.m.AllowFaults(true)
	h2 := hubsim.Start(hubsim.ModeConsume)
	defer h2.Close()
	openSender(t, e2, h2, nil)
	if code, _ := e2.do(t, "POST", "/v1/sessions/s1/fault", map[string]any{"fault": "skip_seq"}, ""); code != 403 {
		t.Fatalf("session did not ask: %d", code)
	}

	// both on: armed, fires, appears in the events and on the hub
	e3 := setup(t, "")
	e3.m.AllowFaults(true)
	h3 := hubsim.Start(hubsim.ModeConsume)
	defer h3.Close()
	openSender(t, e3, h3, map[string]any{"allow_faults": true})
	code, out := e3.do(t, "POST", "/v1/sessions/s1/fault", map[string]any{"fault": "dup_seq"}, "")
	if code != 200 || out["armed"].(map[string]any)["dup_seq"] != float64(1) {
		t.Fatalf("%d %v", code, out)
	}
	if code, _ = e3.do(t, "POST", "/v1/sessions/s1/fault", map[string]any{"fault": "bogus"}, ""); code != 400 {
		t.Fatalf("unknown fault: %d", code)
	}
	e3.do(t, "POST", "/v1/sessions/s1/orders", map[string]any{"orders": []map[string]any{
		{"order_id": "0000000000000001", "app_data": app(1, "0001")}, {"order_id": "0000000000000002", "app_data": app(2, "0001")}}}, "")
	waitFor(t, "hub sees the duplicate", func() bool { return h3.Count() == 2 && h3.Stat().SeqErrors == 1 })
	_, ev := e3.do(t, "GET", "/v1/sessions/s1/events", nil, "")
	found := false
	for _, x := range ev["events"].([]any) {
		if x.(map[string]any)["kind"] == "fault" && strings.Contains(x.(map[string]any)["message"].(string), "dup_seq") {
			found = true
		}
	}
	if !found {
		t.Fatalf("no fault event: %v", ev)
	}
}

func TestWrongStartIDFaultArmedAtOpen(t *testing.T) {
	e := setup(t, "")
	e.m.AllowFaults(true)
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	h.HubStartReq = true
	openSender(t, e, h, map[string]any{"allow_faults": true, "faults": []string{"wrong_start_id"}})
	waitFor(t, "hub saw the bad START-ACK", func() bool { return h.Stat().InvalidStartAck == 1 })
	// asking for a fault on a session that may not have faults is refused at open
	e2 := setup(t, "")
	h2 := hubsim.Start(hubsim.ModeConsume)
	defer h2.Close()
	code, out := openSender(t, e2, h2, map[string]any{"faults": []string{"wrong_start_id"}})
	if code != 403 {
		t.Fatalf("%d %v", code, out)
	}
}
