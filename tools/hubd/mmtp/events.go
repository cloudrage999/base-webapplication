package mmtp

import (
	"sync"
	"time"
)

// Event is one line of a session's diagnostic history: what the hub said and what we did about it.
// Reasons (refusals, disconnects, error indicators) carry the plain-words explanation.
type Event struct {
	ID      uint64    `json:"id"`
	Time    time.Time `json:"time"`
	Level   string    `json:"level"`          // info | warn | error | fault
	Kind    string    `json:"kind"`           // conx_req, conx_ack, conx_nack, start_*, ready, err_ind, dcnx, sync_*, fault, closed, ...
	Message string    `json:"message"`        // one readable line
	Code    int       `json:"code,omitempty"` // reason code when there is one
	Name    string    `json:"name,omitempty"` // reason name
	Hint    string    `json:"hint,omitempty"` // what to do about it
}

const eventCap = 200

type eventLog struct {
	mu   sync.Mutex
	buf  []Event
	next uint64 // id of the next event
}

func (l *eventLog) add(e Event) {
	l.mu.Lock()
	l.next++
	e.ID = l.next
	if e.Time.IsZero() {
		e.Time = time.Now()
	}
	if len(l.buf) == eventCap {
		copy(l.buf, l.buf[1:])
		l.buf = l.buf[:eventCap-1]
	}
	l.buf = append(l.buf, e)
	l.mu.Unlock()
}

func (l *eventLog) since(after uint64, max int) ([]Event, uint64) {
	l.mu.Lock()
	defer l.mu.Unlock()
	var out []Event
	for _, e := range l.buf {
		if e.ID > after {
			out = append(out, e)
		}
	}
	if max > 0 && len(out) > max {
		out = out[len(out)-max:]
	}
	return out, l.next
}

// Events returns the events with id > after (at most max, newest kept) and the current head id.
func (s *Session) Events(after uint64, max int) ([]Event, uint64) { return s.events.since(after, max) }

func (s *Session) emit(level, kind, msg string) {
	s.events.add(Event{Level: level, Kind: kind, Message: msg})
}

// note records a reason-carrying event.
func (s *Session) note(level, kind, what string, r Reason) {
	s.events.add(Event{Level: level, Kind: kind, Message: what + ": " + r.Name + " - " + r.Meaning, Code: r.Code, Name: r.Name, Hint: r.Hint})
}
