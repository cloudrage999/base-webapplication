package loopback

import (
	"bufio"
	"io"
	"net"
	"testing"
	"time"

	"marketsim/hubd/mmtp"
)

type cli struct {
	t *testing.T
	c net.Conn
	r *bufio.Reader
}

func dial(t *testing.T, addr, user, pass string) (*cli, int, []byte) {
	c, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { c.Close() })
	k := &cli{t, c, bufio.NewReader(c)}
	c.Write(mmtp.Frame(nil, mmtp.TConnReq, mmtp.ConnReqBody(user, pass)))
	typ, body := k.read()
	return k, typ, body
}

func (k *cli) read() (int, []byte) {
	k.c.SetReadDeadline(time.Now().Add(3 * time.Second))
	hdr := make([]byte, mmtp.HeaderLen)
	if _, err := io.ReadFull(k.r, hdr); err != nil {
		k.t.Fatalf("read: %v", err)
	}
	size, _ := mmtp.FrameSize(hdr)
	typ, _ := mmtp.FrameType(hdr)
	rest := make([]byte, size-mmtp.HeaderLen)
	io.ReadFull(k.r, rest)
	return typ, rest[:len(rest)-1]
}

func (k *cli) start() {
	k.c.Write(mmtp.Frame(nil, mmtp.TStartReq, mmtp.StartReqBody("", true)))
	if typ, _ := k.read(); typ != mmtp.TStartAck {
		k.t.Fatalf("start: type %d", typ)
	}
}

func (k *cli) send(seq int64, app string) {
	adm, _ := mmtp.M0Admin(int(seq), "010203040500", "001")
	k.c.Write(mmtp.AppendData(nil, seq, adm, []byte(app)))
}

func newHub(t *testing.T, cfg Config) *Hub {
	cfg.InAddr, cfg.OutAddr = "127.0.0.1:0", "127.0.0.1:0"
	h, err := Start(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(h.Close)
	return h
}

func order(id, typ string) string { return id + typ + " rest-of-order" }

func readResp(t *testing.T, k *cli) (int64, string) {
	typ, body := k.read()
	if typ != mmtp.TData {
		t.Fatalf("want DATA got %d", typ)
	}
	seq, _, app, err := mmtp.ParseDataBody(body)
	if err != nil {
		t.Fatal(err)
	}
	return seq, string(app)
}

func TestModes(t *testing.T) {
	cases := []struct {
		mode Mode
		want []string
	}{
		{ModeAck, []string{"00000000000000010172"}},
		{ModeFill, []string{"00000000000000010172", "00000000000000010105"}},
		{ModeReject, []string{"00000000000000010144"}},
		{ModeEcho, []string{order("0000000000000001", "0001")}},
	}
	for _, tc := range cases {
		t.Run(string(tc.mode), func(t *testing.T) {
			h := newHub(t, Config{Mode: tc.mode})
			out, typ, _ := dial(t, h.OutAddr(), "U", "p")
			if typ != mmtp.TConnAck {
				t.Fatal(typ)
			}
			out.start()
			in, typ, _ := dial(t, h.InAddr(), "U", "p")
			if typ != mmtp.TConnAck {
				t.Fatal(typ)
			}
			in.start()
			in.send(1, order("0000000000000001", "0001"))
			for i, w := range tc.want {
				seq, app := readResp(t, out)
				if seq != int64(i+1) {
					t.Fatalf("seq %d", seq)
				}
				if tc.mode == ModeEcho {
					if app != w {
						t.Fatalf("echo %q", app)
					}
				} else if app[:20] != w {
					t.Fatalf("got %q want %q", app[:20], w)
				}
			}
		})
	}
}

func TestResponsesWaitForReceiver(t *testing.T) {
	h := newHub(t, Config{Mode: ModeAck})
	in, _, _ := dial(t, h.InAddr(), "U", "p")
	in.start()
	for i := int64(1); i <= 3; i++ {
		in.send(i, order("000000000000000"+string(rune('0'+i)), "0001"))
	}
	deadline := time.Now().Add(2 * time.Second)
	for h.Stats().Queued != 3 && time.Now().Before(deadline) {
		time.Sleep(5 * time.Millisecond)
	}
	if h.Stats().Queued != 3 {
		t.Fatalf("%+v", h.Stats())
	}
	out, _, _ := dial(t, h.OutAddr(), "U", "p")
	out.start()
	for want := int64(1); want <= 3; want++ {
		if seq, _ := readResp(t, out); seq != want {
			t.Fatalf("seq %d", seq)
		}
	}
}

func TestSequenceGapIsRefused(t *testing.T) {
	h := newHub(t, Config{})
	in, _, _ := dial(t, h.InAddr(), "U", "p")
	in.start()
	in.send(1, order("0000000000000001", "0001"))
	in.send(3, order("0000000000000003", "0001"))
	typ, body := in.read()
	if typ != mmtp.TError || string(body[:2]) != "01" {
		t.Fatalf("%d %q", typ, body)
	}
	if h.Stats().SeqErrors != 1 || h.Stats().OrdersIn != 1 {
		t.Fatalf("%+v", h.Stats())
	}
}

func TestAccountsAndRefusals(t *testing.T) {
	h := newHub(t, Config{Accounts: map[string]string{"GOOD": "pw"}, MaxConns: 1})
	if _, typ, body := dial(t, h.InAddr(), "NOPE", "pw"); typ != mmtp.TConnNack || string(body) != "03" {
		t.Fatalf("unknown user: %d %q", typ, body)
	}
	if _, typ, body := dial(t, h.InAddr(), "GOOD", "bad"); typ != mmtp.TConnNack || string(body) != "01" {
		t.Fatalf("bad password: %d %q", typ, body)
	}
	if _, typ, _ := dial(t, h.InAddr(), "GOOD", "pw"); typ != mmtp.TConnAck {
		t.Fatal("good login refused")
	}
	if _, typ, body := dial(t, h.InAddr(), "GOOD", "pw"); typ != mmtp.TConnNack || string(body) != "07" {
		t.Fatalf("second conn: %d %q", typ, body)
	}
}

func TestDropAndDelay(t *testing.T) {
	h := newHub(t, Config{Mode: ModeDrop})
	in, _, _ := dial(t, h.InAddr(), "U", "p")
	in.start()
	in.send(1, order("0000000000000001", "0001"))
	time.Sleep(100 * time.Millisecond)
	if s := h.Stats(); s.OrdersIn != 1 || s.Queued != 0 {
		t.Fatalf("%+v", s)
	}
	h.SetMode(ModeAck)
	h.SetDelay(60 * time.Millisecond)
	out, _, _ := dial(t, h.OutAddr(), "U", "p")
	out.start()
	t0 := time.Now()
	in.send(2, order("0000000000000002", "0001"))
	readResp(t, out)
	if time.Since(t0) < 55*time.Millisecond {
		t.Fatalf("delay not applied: %v", time.Since(t0))
	}
}
