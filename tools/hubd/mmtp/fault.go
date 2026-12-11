package mmtp

import (
	"errors"
	"fmt"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

// Protocol fault injection: deliberately break the protocol ONCE so the hub's (or a test hub's) error handling
// can be observed. Off unless Config.AllowFaults is set (hubd: HUBD_ALLOW_FAULTS=1 AND the session asked for it).
const (
	FaultSkipSeq       = "skip_seq"       // next data batch starts one sequence number too high (a gap)
	FaultDupSeq        = "dup_seq"        // first frame of the next batch is sent twice (duplicate sequence)
	FaultBadField      = "bad_field"      // first frame of the next batch carries an invalid app length field
	FaultBadETX        = "bad_etx"        // last frame of the next batch ends with a wrong end byte
	FaultDropSyncAck   = "drop_sync_ack"  // the next SYNC-ACK from the hub is ignored (window stall until the ack timer)
	FaultWrongStartID  = "wrong_start_id" // the next START-ACK we send (answering a hub START-REQ) quotes a wrong message id
	FaultMuteHeartbeat = "mute_heartbeat" // no HEARTBEAT is sent for `param` seconds (default 30)
	FaultAbort         = "abort"          // drop the TCP connection without DCNX-REQ
)

type FaultSpec struct {
	Name        string `json:"name"`
	Description string `json:"description"`
	Roles       string `json:"roles"` // sender | any
	Param       string `json:"param,omitempty"`
}

var faultCatalog = []FaultSpec{
	{FaultSkipSeq, "Next data batch skips a sequence number (the hub should answer ERR-IND 1, sequence inconsistency).", "sender", ""},
	{FaultDupSeq, "Next data batch repeats its first message (the hub should answer ERR-IND 2, already received).", "sender", ""},
	{FaultBadField, "Next data batch has an invalid length field in its first message (the hub should answer ERR-IND 3 or close).", "sender", ""},
	{FaultBadETX, "Next data batch ends with a wrong end byte (the hub should answer ERR-IND 5 or close).", "sender", ""},
	{FaultDropSyncAck, "Ignore the next SYNC-ACK from the hub: shows how the sender copes with a lost acknowledgement.", "sender", ""},
	{FaultWrongStartID, "Answer the hub's next START-REQ with a wrong message id (the hub should disconnect with reason 5). Arm it when opening the session.", "sender", ""},
	{FaultMuteHeartbeat, "Stop sending HEARTBEAT for a while: shows the hub's idle-timeout behaviour.", "any", "seconds (default 30)"},
	{FaultAbort, "Cut the TCP connection without a disconnect request.", "any", ""},
}

// FaultCatalog lists the faults this build can inject.
func FaultCatalog() []FaultSpec { return append([]FaultSpec(nil), faultCatalog...) }

var ErrFaultsDisabled = errors.New("fault injection is not enabled for this session")

type faultState struct {
	mu      sync.Mutex
	pending map[string]int
	count   atomic.Int32 // number of armed one-shot faults: the hot path reads only this
	muteTo  atomic.Int64 // unix ns until which heartbeats are muted
}

// ArmFault arms a one-shot fault. param is only used by mute_heartbeat (seconds).
func (s *Session) ArmFault(name string, param int) error {
	if !s.cfg.AllowFaults {
		return ErrFaultsDisabled
	}
	var spec *FaultSpec
	for i := range faultCatalog {
		if faultCatalog[i].Name == name {
			spec = &faultCatalog[i]
		}
	}
	if spec == nil {
		return fmt.Errorf("unknown fault %q", name)
	}
	if spec.Roles == "sender" && s.cfg.Role != RoleSender {
		return fmt.Errorf("fault %q applies to sender sessions only", name)
	}
	switch name {
	case FaultAbort:
		s.emit("fault", "fault", "fault abort: dropping the TCP connection now")
		go s.fail(errors.New("fault injection: connection aborted"))
		return nil
	case FaultMuteHeartbeat:
		if param <= 0 {
			param = 30
		}
		s.faults.muteTo.Store(time.Now().Add(time.Duration(param) * time.Second).UnixNano())
		s.emit("fault", "fault", fmt.Sprintf("fault mute_heartbeat: no heartbeats for %ds", param))
		return nil
	}
	s.faults.mu.Lock()
	if s.faults.pending == nil {
		s.faults.pending = map[string]int{}
	}
	s.faults.pending[name]++
	s.faults.count.Add(1)
	s.faults.mu.Unlock()
	s.emit("fault", "fault", "fault "+name+" armed")
	return nil
}

// ArmedFaults lists the faults that are armed and have not fired yet.
func (s *Session) ArmedFaults() map[string]int {
	s.faults.mu.Lock()
	defer s.faults.mu.Unlock()
	out := map[string]int{}
	for k, v := range s.faults.pending {
		if v > 0 {
			out[k] = v
		}
	}
	return out
}

// takeFault consumes one armed instance of name. Cheap when nothing is armed (one atomic load).
func (s *Session) takeFault(name string) bool {
	if s.faults.count.Load() == 0 {
		return false
	}
	s.faults.mu.Lock()
	defer s.faults.mu.Unlock()
	if s.faults.pending[name] > 0 {
		s.faults.pending[name]--
		s.faults.count.Add(-1)
		return true
	}
	return false
}

func (s *Session) heartbeatMuted() bool {
	t := s.faults.muteTo.Load()
	return t != 0 && time.Now().UnixNano() < t
}

// applyDataFaults builds the wire bytes for a batch, applying any armed data faults. seq is the last used
// sequence number; it returns the bytes and the new last sequence number.
func (s *Session) applyDataFaults(orders []Order, seq int64) ([]byte, int64) {
	var frames [][]byte
	if s.takeFault(FaultSkipSeq) {
		seq++
		s.emit("fault", "fault", fmt.Sprintf("fault skip_seq fired: first message of the batch uses sequence %d (gap)", seq+1))
	}
	for _, o := range orders {
		seq++
		frames = append(frames, AppendData(nil, seq, o.Admin, o.App))
	}
	if s.takeFault(FaultBadField) && len(frames) > 0 {
		copy(frames[0][19:23], "9999")
		s.emit("fault", "fault", "fault bad_field fired: invalid app length in the first message")
	}
	if s.takeFault(FaultDupSeq) && len(frames) > 0 {
		frames = append([][]byte{frames[0]}, frames...)
		s.emit("fault", "fault", "fault dup_seq fired: first message sent twice")
	}
	if s.takeFault(FaultBadETX) && len(frames) > 0 {
		last := frames[len(frames)-1]
		last[len(last)-1] = 0x04
		s.emit("fault", "fault", "fault bad_etx fired: wrong end byte on the last message")
	}
	var n int
	for _, f := range frames {
		n += len(f)
	}
	buf := make([]byte, 0, n)
	for _, f := range frames {
		buf = append(buf, f...)
	}
	return buf, seq
}

// FaultNames returns the catalog names, sorted (for tests / messages).
func FaultNames() []string {
	var n []string
	for _, f := range faultCatalog {
		n = append(n, f.Name)
	}
	sort.Strings(n)
	return n
}
