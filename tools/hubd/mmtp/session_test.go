package mmtp_test

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"

	"marketsim/hubd/internal/hubsim"
	"marketsim/hubd/mmtp"
)

func ctx(t *testing.T, d time.Duration) context.Context {
	c, cancel := context.WithTimeout(context.Background(), d)
	t.Cleanup(cancel)
	return c
}

func eventually(t *testing.T, what string, f func() bool) {
	t.Helper()
	for i := 0; i < 500; i++ {
		if f() {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("timeout waiting for %s", what)
}

func order(i int) mmtp.Order {
	admin, _ := mmtp.M0Admin(i%999999+1, "101012000000", "001")
	app := []byte(fmt.Sprintf("%016d0001", i))
	app = append(app, make([]byte, 207)...)
	for j := 20; j < len(app); j++ {
		app[j] = ' '
	}
	return mmtp.Order{Admin: admin, App: app}
}

func newSender(t *testing.T, h *hubsim.Hub, window int, mod func(*mmtp.Config)) *mmtp.Session {
	cfg := mmtp.Config{Addr: h.Addr(), Username: "SIM", Password: "pw", Role: mmtp.RoleSender, WindowSize: window}
	if mod != nil {
		mod(&cfg)
	}
	s := mmtp.New(cfg, mmtp.Callbacks{OnLog: func(l, m string) { t.Logf("[%s] %s", l, m) }})
	if err := s.Connect(ctx(t, 5*time.Second)); err != nil {
		t.Fatalf("connect: %v", err)
	}
	t.Cleanup(func() { s.Close(); h.Close() })
	return s
}

func TestSenderHandshakeVariants(t *testing.T) {
	for _, tc := range []struct {
		name         string
		newAck, hubS bool
	}{{"client-start/old-ack", false, false}, {"client-start/new-ack", true, false}, {"hub-start/old-ack", false, true}} {
		t.Run(tc.name, func(t *testing.T) {
			h := hubsim.Start(hubsim.ModeConsume)
			h.NewCnxAck, h.HubStartReq = tc.newAck, tc.hubS
			s := newSender(t, h, 100, nil)
			if !s.Ready() {
				t.Fatal("not ready")
			}
			n, err := s.SendBatch([]mmtp.Order{order(1), order(2), order(3)})
			if err != nil || n != 3 {
				t.Fatalf("send: %d %v", n, err)
			}
			eventually(t, "hub to receive 3", func() bool { return h.Count() == 3 })
			if h.Stat().SeqErrors != 0 {
				t.Fatalf("seq errors %d", h.Stat().SeqErrors)
			}
		})
	}
}

func TestConnectRejected(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	defer h.Close()
	h.RejectConn = true
	s := mmtp.New(mmtp.Config{Addr: h.Addr(), Username: "X", Password: "y", Role: mmtp.RoleSender}, mmtp.Callbacks{})
	err := s.Connect(ctx(t, 3*time.Second))
	if err == nil || !errors.Is(err, mmtp.ErrNack) {
		t.Fatalf("want ErrNack, got %v", err)
	}
}

func TestWindowIsNeverExceeded(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	h.AckLatency = 3 * time.Millisecond
	s := newSender(t, h, 100, nil)
	const total = 5000
	orders := make([]mmtp.Order, total)
	for i := range orders {
		orders[i] = order(i + 1)
	}
	n, err := s.SendAll(ctx(t, 20*time.Second), orders)
	if err != nil || n != total {
		t.Fatalf("SendAll: %d %v (%+v)", n, err, s.Snapshot())
	}
	eventually(t, "hub to receive everything", func() bool { return h.Count() == total })
	h.Close()
	if h.Stat().SeqErrors != 0 {
		t.Fatalf("hub saw %d sequence errors", h.Stat().SeqErrors)
	}
	if h.Stat().MaxOutstanding > 100 {
		t.Fatalf("window exceeded: %d unacknowledged > 100", h.Stat().MaxOutstanding)
	}
	for i, m := range h.Stat().Received {
		if m.Seq != int64(i+1) {
			t.Fatalf("msg %d has seq %d", i, m.Seq)
		}
	}
	st := s.Snapshot()
	if st.SyncReqSent == 0 || st.SyncAckReceived == 0 || st.SyncRTTAvgMs <= 0 {
		t.Fatalf("flow control did not run: %+v", st)
	}
	t.Logf("window=100: %d sync-req, rtt avg %.2fms, max outstanding %d", st.SyncReqSent, st.SyncRTTAvgMs, h.Stat().MaxOutstanding)
}

func TestBatchStopsAtWindowWhenHubIsSilent(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	h.DropAcks = true
	s := newSender(t, h, 100, func(c *mmtp.Config) { c.AckTimer = 20 * time.Millisecond })
	orders := make([]mmtp.Order, 250)
	for i := range orders {
		orders[i] = order(i + 1)
	}
	t0 := time.Now()
	n, err := s.SendBatch(orders)
	if err != nil || n != 100 {
		t.Fatalf("first batch: %d %v, want 100", n, err)
	}
	if n, _ = s.SendBatch(orders[100:]); n != 0 {
		t.Fatalf("window full but sent %d", n)
	}
	c, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	got, err := s.SendAll(c, orders[100:])
	if got != 0 || !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("SendAll on a stalled window: %d %v", got, err)
	}
	if h.Count() != 100 {
		t.Fatalf("hub has %d", h.Count())
	}
	// the safety timer re-asks for an ack while the window is stalled, but at most once per timer period (no spam)
	eventually(t, "a SYNC-REQ", func() bool { h.RequestSync(); return s.Snapshot().SyncReqSent >= 1 })
	time.Sleep(150 * time.Millisecond)
	if st, max := s.Snapshot(), int64(time.Since(t0)/(20*time.Millisecond))+3; st.SyncReqSent > max {
		t.Fatalf("SYNC-REQ spam: %d (max %d)", st.SyncReqSent, max)
	}
}

func TestConcurrentSendersKeepSequenceOrder(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 5000, nil)
	var wg sync.WaitGroup
	for g := 0; g < 8; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				if _, err := s.SendBatch([]mmtp.Order{order(g*1000 + i), order(g*1000 + i + 500)}); err != nil {
					t.Error(err)
					return
				}
			}
		}(g)
	}
	wg.Wait()
	eventually(t, "1600 messages", func() bool { return h.Count() == 1600 })
	if h.Stat().SeqErrors != 0 {
		t.Fatalf("out-of-order sequence numbers on the wire: %d", h.Stat().SeqErrors)
	}
}

func newReceiver(t *testing.T, h *hubsim.Hub, got chan<- [3][]byte) *mmtp.Session {
	s := mmtp.New(mmtp.Config{Addr: h.Addr(), Username: "RCV", Password: "pw", Role: mmtp.RoleReceiver, Heartbeat: time.Hour},
		mmtp.Callbacks{
			OnData: func(seq int64, admin, app []byte) {
				if got != nil {
					got <- [3][]byte{[]byte(fmt.Sprint(seq)), append([]byte(nil), admin...), append([]byte(nil), app...)}
				}
			},
			OnLog: func(l, m string) { t.Logf("[%s] %s", l, m) },
		})
	if err := s.Connect(ctx(t, 5*time.Second)); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close(); h.Close() })
	return s
}

func TestReceiverGetsFeedInOrderAndAnswersSync(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	got := make(chan [3][]byte, 2000)
	s := newReceiver(t, h, got)
	for i := 1; i <= 1000; i++ {
		h.Push(fmt.Sprintf("%06d", i), []byte(fmt.Sprintf("%016d0172payload", i)))
	}
	for i := 1; i <= 1000; i++ {
		select {
		case m := <-got:
			if string(m[0]) != fmt.Sprint(i) {
				t.Fatalf("got seq %s want %d", m[0], i)
			}
		case <-time.After(3 * time.Second):
			t.Fatalf("timeout at %d", i)
		}
	}
	h.RequestSync()
	eventually(t, "SYNC-ACK", func() bool { h.RequestSync(); return h.Stat().ClientSyncAcks > 0 })
	if h.Stat().LastSyncAck != 1000 {
		t.Fatalf("SYNC-ACK carried %d, want 1000", h.Stat().LastSyncAck)
	}
	if s.Snapshot().Received != 1000 {
		t.Fatalf("%+v", s.Snapshot())
	}
}

func TestReceiverSequenceGapRestartsFeed(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	got := make(chan [3][]byte, 10)
	s := newReceiver(t, h, got)
	h.Push("000001", []byte("0000000000000001"+"0172"))
	h.Push("000002", []byte("0000000000000002"+"0172"))
	h.PushSeq(5, "000005", []byte("0000000000000005"+"0172")) // gap
	eventually(t, "START-REQ after the gap", func() bool { return h.Stat().StartReqs >= 2 })
	if s.Snapshot().SeqGaps != 1 || s.Snapshot().Received != 2 {
		t.Fatalf("%+v", s.Snapshot())
	}
	if len(got) != 2 {
		t.Fatalf("the gapped frame must not be delivered (got %d)", len(got))
	}
}

func TestParserHandlesFragmentsAndGarbage(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	got := make(chan [3][]byte, 10)
	s := newReceiver(t, h, got)
	admin := make([]byte, 128)
	for i := range admin {
		admin[i] = ' '
	}
	copy(admin, "M0")
	var wire []byte
	wire = append(wire, "noise\r\n"...) // garbage before a frame is skipped
	wire = mmtp.AppendData(wire, 1, admin, []byte("0000000000000001"+"0105"+"xxxxxxxx"))
	wire = mmtp.AppendData(wire, 2, admin, []byte("0000000000000002"+"0105"+"yyyyyyyy"))
	h.WriteRaw(wire, 1, 0) // byte by byte
	for i := 1; i <= 2; i++ {
		select {
		case m := <-got:
			if string(m[0]) != fmt.Sprint(i) {
				t.Fatalf("seq %s", m[0])
			}
		case <-time.After(2 * time.Second):
			t.Fatal("timeout")
		}
	}
	if s.Snapshot().Received != 2 {
		t.Fatal("count")
	}
}

func TestBadFrameClosesSession(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	s := newReceiver(t, h, nil)
	h.WriteRaw([]byte("\x0200xx23garbage\x03"), 0, 0)
	select {
	case <-s.Done():
	case <-time.After(2 * time.Second):
		t.Fatal("session should close on an unparseable size field")
	}
	eventually(t, "ERR-IND to hub", func() bool { return h.Stat().Errors > 0 })
}

func TestPingAndHeartbeat(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	newSender(t, h, 100, func(c *mmtp.Config) { c.Heartbeat = 40 * time.Millisecond })
	h.Ping("12345")
	eventually(t, "PONG", func() bool { return h.Stat().Pongs == 1 })
	eventually(t, "HEARTBEAT after 40ms of silence", func() bool { return h.Stat().Heartbeats >= 2 })
}

func TestGracefulCloseSendsDisconnect(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, nil)
	s.Close()
	if !h.Stat().Dcnx {
		t.Fatal("hub never saw DCNX-REQ")
	}
	select {
	case <-s.Done():
	default:
		t.Fatal("session not closed")
	}
	if _, err := s.SendBatch([]mmtp.Order{order(1)}); err == nil {
		t.Fatal("send after close must fail")
	}
}

func TestHubInitiatedDisconnect(t *testing.T) {
	h := hubsim.Start(hubsim.ModeFeed)
	s := newReceiver(t, h, nil)
	h.SendDcnx()
	select {
	case <-s.Done():
	case <-time.After(2 * time.Second):
		t.Fatal("receiver should close after DCNX-REQ")
	}
}

func TestHubGoneClosesSession(t *testing.T) {
	h := hubsim.Start(hubsim.ModeConsume)
	s := newSender(t, h, 100, nil)
	h.Close()
	select {
	case <-s.Done():
	case <-time.After(2 * time.Second):
		t.Fatal("session should notice the hub going away")
	}
}
