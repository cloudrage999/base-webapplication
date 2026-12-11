package mmtp_test

import (
	"errors"
	"strings"
	"testing"
	"time"

	"marketsim/hubd/internal/hubsim"
	"marketsim/hubd/mmtp"
)

func kinds(evs []mmtp.Event) string {
	var k []string
	for _, e := range evs {
		k = append(k, e.Kind)
	}
	return strings.Join(k, ",")
}

func hasKind(evs []mmtp.Event, kind string) *mmtp.Event {
	for i := range evs {
		if evs[i].Kind == kind {
			return &evs[i]
		}
	}
	return nil
}

func TestExplainTablesAreComplete(t *testing.T) {
	want := map[string]int{mmtp.KindConxNack: 7, mmtp.KindStartNack: 3, mmtp.KindDcnx: 10, mmtp.KindErrInd: 6}
	for kind, n := range want {
		if got := len(mmtp.AllReasons()[kind]); got != n {
			t.Errorf("%s: %d reasons, want %d", kind, got, n)
		}
		for _, r := range mmtp.AllReasons()[kind] {
			if r.Name == "" || r.Meaning == "" || r.Hint == "" {
				t.Errorf("%s %d incomplete: %+v", kind, r.Code, r)
			}
		}
	}
	if r := mmtp.Explain(mmtp.KindStartNack, 3); r.Name != "MESSAGE_ID_NOT_FOUND" {
		t.Fatalf("start-nack 3: %+v", r)
	}
	if r := mmtp.Explain(mmtp.KindStartNack, 1); r.Name != "START_REQUEST_IN_PROGRESS" {
		t.Fatalf("start-nack 1: %+v", r)
	}
	if r := mmtp.Explain(mmtp.KindConxNack, 99); r.Name != "UNKNOWN" {
		t.Fatalf("unknown code: %+v", r)
	}
}

func TestRefusalIsExplainedInErrorAndEvents(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	h.RejectConn, h.NackReason = true, 4
	s := mmtp.New(mmtp.Config{Addr: h.Addr(), Username: "SIM", Password: "pw", Role: mmtp.RoleSender}, mmtp.Callbacks{})
	err := s.Connect(ctx(t, 3*time.Second))
	if err == nil || !errors.Is(err, mmtp.ErrNack) || !strings.Contains(err.Error(), "LAST_CONNECTION_TOO_RECENT") {
		t.Fatalf("error not explained: %v", err)
	}
	evs, _ := s.Events(0, 0)
	e := hasKind(evs, "conx_nack")
	if e == nil || e.Code != 4 || e.Hint == "" {
		t.Fatalf("events %s: %+v", kinds(evs), e)
	}
}

func TestEventsHappyPathAndCursor(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, nil)
	evs, head := s.Events(0, 0)
	for _, k := range []string{"tcp", "conx_req", "conx_ack", "start_ack", "ready"} {
		if hasKind(evs, k) == nil {
			t.Fatalf("missing %q in %s", k, kinds(evs))
		}
	}
	if more, _ := s.Events(head, 0); len(more) != 0 {
		t.Fatalf("events after head: %s", kinds(more))
	}
}

func TestEventRingIsBounded(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.AllowFaults = true })
	for i := 0; i < 500; i++ {
		s.ArmFault("skip_seq", 0)
	}
	evs, head := s.Events(0, 0)
	if len(evs) != 200 || head < 500 {
		t.Fatalf("ring: %d events, head %d", len(evs), head)
	}
}

func TestFaultsRefusedUnlessAllowed(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, nil)
	if err := s.ArmFault("skip_seq", 0); !errors.Is(err, mmtp.ErrFaultsDisabled) {
		t.Fatalf("armed without permission: %v", err)
	}
	h2 := hubsim.Start(hubsim.ModeConsume)
	s2 := newSender(t, h2, 100, func(c *mmtp.Config) { c.AllowFaults = true })
	if err := s2.ArmFault("no_such_fault", 0); err == nil {
		t.Fatal("unknown fault accepted")
	}
}

func TestDataFaultsReachTheHub(t *testing.T) {
	type tc struct {
		fault string
		check func(t *testing.T, h *hubsim.Hub, s *mmtp.Session)
	}
	for _, c := range []tc{
		{mmtp.FaultSkipSeq, func(t *testing.T, h *hubsim.Hub, s *mmtp.Session) {
			eventually(t, "hub sees gap and answers ERR-IND", func() bool { return h.Stat().SeqErrors >= 1 && s.Snapshot().ErrIndReceived >= 1 })
			evs, _ := s.Events(0, 0)
			if e := hasKind(evs, "err_ind"); e == nil || e.Code != 1 || e.Hint == "" {
				t.Fatalf("ERR-IND not explained: %s", kinds(evs))
			}
		}},
		{mmtp.FaultDupSeq, func(t *testing.T, h *hubsim.Hub, s *mmtp.Session) {
			eventually(t, "hub sees duplicate", func() bool { return h.Stat().SeqErrors >= 1 })
		}},
		{mmtp.FaultBadETX, func(t *testing.T, h *hubsim.Hub, s *mmtp.Session) {
			eventually(t, "hub sees bad frame", func() bool { return h.Stat().BadFrames >= 1 })
		}},
	} {
		t.Run(c.fault, func(t *testing.T) {
			h := hubsim.Start(hubsim.ModeConsume)
			h.ReplyErrors = true
			s := newSender(t, h, 100, func(cfg *mmtp.Config) { cfg.AllowFaults = true })
			if err := s.ArmFault(c.fault, 0); err != nil {
				t.Fatal(err)
			}
			if got := s.ArmedFaults()[c.fault]; got != 1 {
				t.Fatalf("armed %v", s.ArmedFaults())
			}
			s.SendBatch([]mmtp.Order{order(1), order(2)})
			c.check(t, h, s)
			if got := s.ArmedFaults()[c.fault]; got != 0 {
				t.Fatalf("one-shot fault fired but is still armed: %v", s.ArmedFaults())
			}
			evs, _ := s.Events(0, 0)
			if e := hasKind(evs, "fault"); e == nil || !strings.Contains(strings.ToLower(e.Message), c.fault) {
				t.Fatalf("no fault event: %s", kinds(evs))
			}
		})
	}
}

func TestFaultsAreOneShot(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.AllowFaults = true })
	s.ArmFault(mmtp.FaultDupSeq, 0)
	s.SendBatch([]mmtp.Order{order(1)})
	eventually(t, "dup seen", func() bool { return h.Stat().SeqErrors == 1 })
	n, _ := s.SendBatch([]mmtp.Order{order(2), order(3)})
	if n != 2 {
		t.Fatalf("sent %d", n)
	}
	time.Sleep(100 * time.Millisecond)
	if got := h.Stat().SeqErrors; got != 1 {
		t.Fatalf("a second fault appeared: %d seq errors", got)
	}
}

func TestBadFieldFaultMakesFrameInvalid(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.AllowFaults = true })
	s.ArmFault(mmtp.FaultBadField, 0)
	s.SendBatch([]mmtp.Order{order(1)})
	// hubsim reads frames by their size field, so a bad app length is rejected when parsing the body
	eventually(t, "hub rejects the body", func() bool { return h.Stat().SeqErrors >= 1 })
}

func TestDropSyncAckFault(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 10, func(c *mmtp.Config) { c.AllowFaults = true; c.AckTimer = 50 * time.Millisecond })
	s.ArmFault(mmtp.FaultDropSyncAck, 0)
	s.SendBatch([]mmtp.Order{order(1), order(2), order(3), order(4), order(5), order(6)}) // half window -> SYNC-REQ
	eventually(t, "ack lost then recovered by the timer", func() bool {
		return s.Snapshot().LastSynced == 6 && h.Stat().SyncReqs >= 2
	})
	evs, _ := s.Events(0, 0)
	if hasKind(evs, "fault") == nil {
		t.Fatalf("no fault event: %s", kinds(evs))
	}
}

func TestWrongStartIDMakesTheHubDisconnect(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	h.HubStartReq = true
	s := mmtp.New(mmtp.Config{Addr: h.Addr(), Username: "SIM", Password: "pw", Role: mmtp.RoleSender,
		AllowFaults: true, StartFault: mmtp.FaultWrongStartID}, mmtp.Callbacks{})
	_ = s.Connect(ctx(t, 3*time.Second))
	defer s.Close()
	eventually(t, "hub saw invalid START-ACK", func() bool { return h.Stat().InvalidStartAck == 1 })
	eventually(t, "hub disconnect explained", func() bool {
		evs, _ := s.Events(0, 0)
		e := hasKind(evs, "dcnx")
		return e != nil && e.Code == 5 && e.Name == "INVALID_START_ACK"
	})
}

func TestMuteHeartbeatAndAbort(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.AllowFaults = true; c.Heartbeat = 40 * time.Millisecond })
	eventually(t, "heartbeats flow", func() bool { return h.Stat().Heartbeats >= 2 })
	s.ArmFault(mmtp.FaultMuteHeartbeat, 1)
	time.Sleep(60 * time.Millisecond)
	n := h.Stat().Heartbeats
	time.Sleep(300 * time.Millisecond)
	if h.Stat().Heartbeats > n+1 {
		t.Fatalf("heartbeats continued while muted: %d -> %d", n, h.Stat().Heartbeats)
	}
	s.ArmFault(mmtp.FaultAbort, 0)
	select {
	case <-s.Done():
	case <-time.After(2 * time.Second):
		t.Fatal("abort did not close the session")
	}
	if s.Err() == nil || !strings.Contains(s.Err().Error(), "fault injection") {
		t.Fatalf("err: %v", s.Err())
	}
}

func TestReceiverFaultRolesAreChecked(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.Role = mmtp.RoleReceiver; c.AllowFaults = true })
	if err := s.ArmFault(mmtp.FaultSkipSeq, 0); err == nil {
		t.Fatal("sender-only fault armed on a receiver")
	}
	if err := s.ArmFault(mmtp.FaultMuteHeartbeat, 1); err != nil {
		t.Fatal(err)
	}
}

func TestFaultNamesMatchCatalog(t *testing.T) {
	if len(mmtp.FaultNames()) != 8 || len(mmtp.FaultCatalog()) != 8 {
		t.Fatalf("%v", mmtp.FaultNames())
	}
}
