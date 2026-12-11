package mmtp_test

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"marketsim/hubd/mmtp"
)

// golden.json is produced by scripts/gen_golden.py from the real Python implementation.
type golden struct {
	ConxReq       []string `json:"conx_req"`
	StartReqEmpty []string `json:"start_req_empty"`
	StartReqID    []string `json:"start_req_id"`
	StartReqNext  []string `json:"start_req_next"`
	StartAck      []string `json:"start_ack"`
	SyncAck       []string `json:"sync_ack"`
	DcnxReq       []string `json:"dcnx_req"`
	Heartbeat     []string `json:"heartbeat"`
	Ping          []string `json:"ping"`
	ErrorInd      []string `json:"error_ind"`
	ErrorInd2     []string `json:"error_ind2"`
	SyncReq       []string `json:"sync_req"`
	DataSingle    []string `json:"data_single"`
	DataBatch     []string `json:"data_batch"`
	M0            struct {
		AdminHex string `json:"admin_hex"`
		MsgID    string `json:"msg_id"`
		Counter  int    `json:"counter"`
		SendTime string `json:"send_time"`
		Broker   string `json:"broker"`
	} `json:"m0_admin"`
	Brokers []struct {
		AppHex string `json:"app_hex"`
		Broker string `json:"broker"`
	} `json:"brokers"`
}

func load(t *testing.T) golden {
	b, err := os.ReadFile("../testdata/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	var g golden
	if err := json.Unmarshal(b, &g); err != nil {
		t.Fatal(err)
	}
	return g
}

func same(t *testing.T, name string, want []string, got ...[]byte) {
	t.Helper()
	if len(want) != len(got) {
		t.Fatalf("%s: python wrote %d frames, go builds %d", name, len(want), len(got))
	}
	for i := range want {
		w, _ := hex.DecodeString(want[i])
		if !bytes.Equal(w, got[i]) {
			t.Errorf("%s[%d]\n python %q\n go     %q", name, i, w, got[i])
		}
	}
}

func TestFramesMatchPythonByteForByte(t *testing.T) {
	g := load(t)
	f := func(typ int, body []byte) []byte { return mmtp.Frame(nil, typ, body) }
	same(t, "conx_req", g.ConxReq, f(mmtp.TConnReq, mmtp.ConnReqBody("SIMUSER", "secret", mmtp.OptCheckSeq)))
	same(t, "start_req_empty", g.StartReqEmpty, f(mmtp.TStartReq, mmtp.StartReqBody("", false)))
	same(t, "start_req_id", g.StartReqID, f(mmtp.TStartReq, mmtp.StartReqBody("000123", false)))
	same(t, "start_req_next", g.StartReqNext, f(mmtp.TStartReq, mmtp.StartReqBody("", true)))
	same(t, "start_ack", g.StartAck, f(mmtp.TStartAck, mmtp.StartAckBody(1, "ABC")))
	same(t, "sync_ack", g.SyncAck, f(mmtp.TSyncAck, mmtp.SyncAckBody(77, "000077")))
	same(t, "dcnx_req", g.DcnxReq, f(mmtp.TDcnxReq, mmtp.DcnxReqBody(mmtp.DcnxNormal, 77)))
	same(t, "heartbeat", g.Heartbeat, f(mmtp.THeartbeat, nil))
	same(t, "ping", g.Ping, f(mmtp.TService, mmtp.ServiceBody("PING", []byte("1700000000000"))))
	same(t, "error_ind", g.ErrorInd, f(mmtp.TError, mmtp.ErrorBody(mmtp.ErrOutOfContext, 0, 0, nil)))
	same(t, "error_ind2", g.ErrorInd2, f(mmtp.TError, mmtp.ErrorBody(mmtp.ErrFieldInvalid, 3, 12345678, nil)))
	same(t, "sync_req", g.SyncReq, f(mmtp.TSyncReq, nil))
}

func TestDataFramesMatchPython(t *testing.T) {
	g := load(t)
	admin := append([]byte("M0"), bytes.Repeat([]byte{' '}, 126)...)
	app1 := append([]byte("00000000000000010001"), bytes.Repeat([]byte{'X'}, 207)...)
	app2 := append([]byte("00000000000000020003"), bytes.Repeat([]byte{'Y'}, 35)...)
	same(t, "data_single", g.DataSingle, mmtp.AppendData(nil, 42, admin, app1))
	batch := mmtp.AppendData(nil, 43, admin, app1)
	batch = mmtp.AppendData(batch, 44, admin, app2)
	same(t, "data_batch", g.DataBatch, batch)
}

func TestM0AdminAndBrokerMatchPython(t *testing.T) {
	g := load(t)
	admin, id := mmtp.M0Admin(g.M0.Counter, g.M0.SendTime, g.M0.Broker)
	want, _ := hex.DecodeString(g.M0.AdminHex)
	if !bytes.Equal(admin, want) || id != g.M0.MsgID {
		t.Fatalf("M0 admin differs\n python %q (%s)\n go     %q (%s)", want, g.M0.MsgID, admin, id)
	}
	for _, b := range g.Brokers {
		app, _ := hex.DecodeString(b.AppHex)
		if got := mmtp.BrokerFromApp(app); got != b.Broker {
			t.Errorf("broker for %q...: python %q go %q", strings.TrimSpace(string(app[:min(24, len(app))])), b.Broker, got)
		}
	}
}

func TestParseDataBodyRoundTripAndLimits(t *testing.T) {
	admin := bytes.Repeat([]byte{'a'}, 128)
	app := bytes.Repeat([]byte{'b'}, 300)
	f := mmtp.AppendData(nil, 9, admin, app)
	size, err := mmtp.FrameSize(f)
	if err != nil || size != len(f) {
		t.Fatalf("size %d %v len %d", size, err, len(f))
	}
	seq, a, p, err := mmtp.ParseDataBody(f[mmtp.HeaderLen : len(f)-1])
	if err != nil || seq != 9 || !bytes.Equal(a, admin) || !bytes.Equal(p, app) {
		t.Fatal("round trip", err)
	}
	for _, bad := range [][]byte{nil, []byte("0000000z00010002xx"), []byte("00000001999900020"), []byte("00000001010001000")} {
		if _, _, _, err := mmtp.ParseDataBody(bad); err == nil {
			t.Errorf("accepted %q", bad)
		}
	}
	// largest legal frame still fits the 4-digit size field
	big := mmtp.AppendData(nil, 1, make([]byte, mmtp.AdminMax), make([]byte, mmtp.AppMax))
	if _, err := mmtp.FrameSize(big); err != nil || len(big) > 9999 {
		t.Fatalf("max frame %d %v", len(big), err)
	}
}
