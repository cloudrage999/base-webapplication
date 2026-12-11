package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"sync"
	"sync/atomic"
	"time"

	"marketsim/hubd/mmtp"
)

type SessionSpec struct {
	ID            string `json:"id"`
	Owner         string `json:"owner"` // e.g. "user_7": lets a backend drop everything it started
	Role          string `json:"role"`  // "sender" | "receiver"
	Addr          string `json:"addr"`
	Username      string `json:"username"`
	Password      string `json:"password"`
	Window        int    `json:"window"`
	StartWithNext bool   `json:"start_with_next"`
	// Fault injection (test hubs only): needs HUBD_ALLOW_FAULTS on the daemon AND allow_faults here.
	AllowFaults bool     `json:"allow_faults,omitempty"`
	Faults      []string `json:"faults,omitempty"` // armed at open (wrong_start_id must be armed this way)
}

type entry struct {
	spec     SessionSpec
	sess     *mmtp.Session
	ring     *ring // receivers
	started  time.Time
	counter  atomic.Int64 // M0 message-id counter (sender)
	sendMu   sync.Mutex   // one bulk send at a time per session keeps order sequences contiguous
	closedAt atomic.Int64
	lastErr  atomic.Value // string

	in       chan Response              // receivers: hub frames -> push pipeline
	push     atomic.Pointer[PushConfig] // nil until the backend configures it
	pstats   pushStats
	stop     chan struct{}
	stopOnce sync.Once
}

type Manager struct {
	mu      sync.RWMutex
	byID    map[string]*entry
	ringCap int
	respd   *respdClient // nil = push disabled
	faults  atomic.Bool  // daemon-wide switch for fault injection (HUBD_ALLOW_FAULTS)
}

// AllowFaults is the daemon-level switch; sessions also have to ask for faults in their spec.
func (m *Manager) AllowFaults(v bool)  { m.faults.Store(v) }
func (m *Manager) FaultsAllowed() bool { return m.faults.Load() }

// OpenError is returned when the hub refuses (or cannot be reached): it keeps the session's event history,
// because the session itself is discarded.
type OpenError struct {
	Err    error
	Events []mmtp.Event
}

func (e *OpenError) Error() string { return e.Err.Error() }
func (e *OpenError) Unwrap() error { return e.Err }

func NewManager(ringCap int) *Manager {
	return &Manager{byID: map[string]*entry{}, ringCap: ringCap}
}

// EnablePush turns on hubd->respd pushing (RESPD_ADDR). Without it every response is passed through raw.
func (m *Manager) EnablePush(addr string, retry time.Duration) {
	if addr != "" {
		m.respd = newRespdClient(addr, retry)
	}
}

var (
	ErrExists   = errors.New("session id already exists")
	ErrNotFound = errors.New("no such session")
)

// Open connects a session. A live session with the same id is an error; a dead one is replaced.
func (m *Manager) Open(ctx context.Context, spec SessionSpec) (*entry, error) {
	if spec.ID == "" || spec.Addr == "" {
		return nil, errors.New("id and addr are required")
	}
	var role mmtp.Role
	switch spec.Role {
	case "sender":
		role = mmtp.RoleSender
	case "receiver":
		role = mmtp.RoleReceiver
	default:
		return nil, fmt.Errorf("role must be sender or receiver, got %q", spec.Role)
	}
	if (len(spec.Faults) > 0 || spec.AllowFaults) && !m.faults.Load() {
		return nil, mmtp.ErrFaultsDisabled
	}
	startFault := ""
	for _, f := range spec.Faults {
		if f == mmtp.FaultWrongStartID {
			startFault = f
		}
	}
	m.mu.Lock()
	if old, ok := m.byID[spec.ID]; ok {
		select {
		case <-old.sess.Done():
			delete(m.byID, spec.ID)
		default:
			m.mu.Unlock()
			return nil, ErrExists
		}
	}
	e := &entry{spec: spec, started: time.Now()}
	e.lastErr.Store("")
	cb := mmtp.Callbacks{
		OnLog: func(level, msg string) { log.Printf("[%s] %s: %s", spec.ID, level, msg) },
		OnClosed: func(err error) {
			e.closedAt.Store(time.Now().UnixNano())
			if e.stop != nil {
				e.stopOnce.Do(func() { close(e.stop) })
			}
			if err != nil {
				e.lastErr.Store(err.Error())
			}
			log.Printf("[%s] closed: %v", spec.ID, err)
		},
	}
	if role == mmtp.RoleReceiver {
		e.ring = newRing(m.ringCap)
		e.in = make(chan Response, 16384)
		e.stop = make(chan struct{})
		go e.runPush(m.respd, e.stop)
		cb.OnData = func(seq int64, admin, app []byte) {
			r := Response{Seq: seq, AppData: string(app), RecvUnixNs: time.Now().UnixNano()}
			if len(admin) >= 26 {
				r.MsgID = trim(string(admin[2:26]))
			}
			if len(app) >= 16 {
				r.OrderID = string(app[:16])
			}
			if len(app) >= 20 {
				r.MessageType = trim(string(app[16:20]))
			}
			select { // blocks (TCP back-pressure to the hub) if the pipeline is behind, never after close
			case e.in <- r:
			case <-e.stop:
			}
		}
	}
	e.sess = mmtp.New(mmtp.Config{
		Addr: spec.Addr, Username: spec.Username, Password: spec.Password, Role: role,
		WindowSize: spec.Window, StartWithNext: spec.StartWithNext,
		AllowFaults: spec.AllowFaults && m.faults.Load(), StartFault: startFault,
	}, cb)
	m.byID[spec.ID] = e
	m.mu.Unlock()

	if err := e.sess.Connect(ctx); err != nil {
		m.mu.Lock()
		if m.byID[spec.ID] == e {
			delete(m.byID, spec.ID)
		}
		m.mu.Unlock()
		evs, _ := e.sess.Events(0, 0)
		e.shutdown()
		return nil, &OpenError{Err: err, Events: evs}
	}
	for _, f := range spec.Faults {
		if f != mmtp.FaultWrongStartID {
			if err := e.sess.ArmFault(f, 0); err != nil {
				m.Close(spec.ID)
				return nil, err
			}
		}
	}
	return e, nil
}

func (m *Manager) Get(id string) (*entry, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	e, ok := m.byID[id]
	if !ok {
		return nil, ErrNotFound
	}
	return e, nil
}

func (m *Manager) Close(id string) error {
	m.mu.Lock()
	e, ok := m.byID[id]
	delete(m.byID, id)
	m.mu.Unlock()
	if !ok {
		return ErrNotFound
	}
	e.shutdown()
	return nil
}

// CloseOwner closes every session started by owner, returning how many.
func (m *Manager) CloseOwner(owner string) int {
	m.mu.Lock()
	var victims []*entry
	for id, e := range m.byID {
		if e.spec.Owner == owner {
			victims = append(victims, e)
			delete(m.byID, id)
		}
	}
	m.mu.Unlock()
	for _, e := range victims {
		e.shutdown()
	}
	return len(victims)
}

func (m *Manager) List() []*entry {
	m.mu.RLock()
	defer m.mu.RUnlock()
	out := make([]*entry, 0, len(m.byID))
	for _, e := range m.byID {
		out = append(out, e)
	}
	return out
}

func (m *Manager) CloseAll() {
	for _, e := range m.List() {
		e.shutdown()
	}
}

func (e *entry) shutdown() {
	if e.stop != nil {
		e.stopOnce.Do(func() { close(e.stop) })
	}
	e.sess.Close()
}

func logf(f string, a ...any) { log.Printf(f, a...) }

func trim(s string) string {
	i, j := 0, len(s)
	for i < j && s[i] == ' ' {
		i++
	}
	for j > i && s[j-1] == ' ' {
		j--
	}
	return s[i:j]
}
