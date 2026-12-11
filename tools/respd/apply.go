package main

import (
	"bytes"
	"errors"
	"unicode/utf8"
)

// applyResponse is a line-for-line port of TradingSessionManager._apply_response
// (backend/app/session_manager.py).  The order record is NOT decoded into a tree: a tiny scanner splits the
// top-level object into key -> raw value spans, only status / counted_types / responses are interpreted, and
// the record is re-emitted with every other field byte-for-byte as it was (raw_order_data, user_id, sent_at,
// and any field a later version adds).  New responses are appended textually to the raw array.
type kv struct {
	key string
	raw []byte
}

type record struct {
	fields    []kv
	counted   []string
	respRaw   []byte // inside of the "responses" array, no brackets
	hasResp   bool
	status    string
	hasStatus bool
	statusSet bool
	extra     [][]byte // response entries appended by this run
	setKeys   map[string][]byte
}

var errBadJSON = errors.New("malformed order record")

func skipWS(b []byte, i int) int {
	for i < len(b) && (b[i] == ' ' || b[i] == '\n' || b[i] == '\t' || b[i] == '\r') {
		i++
	}
	return i
}

// scanValue returns the end index (exclusive) of the JSON value starting at i.
func scanValue(b []byte, i int) (int, error) {
	if i >= len(b) {
		return 0, errBadJSON
	}
	switch b[i] {
	case '"':
		return scanString(b, i)
	case '{', '[':
		depth := 0
		for j := i; j < len(b); j++ {
			switch b[j] {
			case '"':
				e, err := scanString(b, j)
				if err != nil {
					return 0, err
				}
				j = e - 1
			case '{', '[':
				depth++
			case '}', ']':
				depth--
				if depth == 0 {
					return j + 1, nil
				}
			}
		}
		return 0, errBadJSON
	default: // number, true, false, null
		j := i
		for j < len(b) && b[j] != ',' && b[j] != '}' && b[j] != ']' && b[j] != ' ' && b[j] != '\n' && b[j] != '\t' && b[j] != '\r' {
			j++
		}
		if j == i {
			return 0, errBadJSON
		}
		return j, nil
	}
}

func scanString(b []byte, i int) (int, error) {
	for j := i + 1; j < len(b); j++ {
		switch b[j] {
		case '\\':
			j++
		case '"':
			return j + 1, nil
		}
	}
	return 0, errBadJSON
}

// unquoteSimple decodes a JSON string value; record keys and status/type strings are plain ASCII in practice,
// anything with escapes is passed through a slower correct path.
func unquote(raw []byte) (string, bool) {
	if len(raw) < 2 || raw[0] != '"' {
		return "", false
	}
	in := raw[1 : len(raw)-1]
	if bytes.IndexByte(in, '\\') < 0 {
		return string(in), true
	}
	out := make([]byte, 0, len(in))
	for i := 0; i < len(in); i++ {
		if in[i] != '\\' {
			out = append(out, in[i])
			continue
		}
		i++
		if i >= len(in) {
			return "", false
		}
		switch in[i] {
		case 'n':
			out = append(out, '\n')
		case 't':
			out = append(out, '\t')
		case 'r':
			out = append(out, '\r')
		case 'b':
			out = append(out, '\b')
		case 'f':
			out = append(out, '\f')
		case '/', '\\', '"':
			out = append(out, in[i])
		default:
			return "", false // \uXXXX in a key/status: not produced by this app
		}
	}
	return string(out), true
}

func decodeRecord(b []byte) (*record, error) {
	r := &record{}
	i := skipWS(b, 0)
	if i >= len(b) || b[i] != '{' {
		return nil, errBadJSON
	}
	i = skipWS(b, i+1)
	for i < len(b) && b[i] != '}' {
		ke, err := scanString(b, i)
		if err != nil {
			return nil, err
		}
		key, ok := unquote(b[i:ke])
		if !ok {
			return nil, errBadJSON
		}
		i = skipWS(b, ke)
		if i >= len(b) || b[i] != ':' {
			return nil, errBadJSON
		}
		i = skipWS(b, i+1)
		ve, err := scanValue(b, i)
		if err != nil {
			return nil, err
		}
		raw := b[i:ve]
		switch key {
		case "counted_types":
			if !isNull(raw) {
				if raw[0] != '[' {
					return nil, errBadJSON
				}
				for p := 1; p < len(raw); {
					if raw[p] == '"' {
						e, err := scanString(raw, p)
						if err != nil {
							return nil, err
						}
						s, ok := unquote(raw[p:e])
						if !ok {
							return nil, errBadJSON
						}
						r.counted = append(r.counted, s)
						p = e
					} else {
						p++
					}
				}
			}
		case "responses":
			if !isNull(raw) {
				if raw[0] != '[' {
					return nil, errBadJSON
				}
				r.respRaw = bytes.TrimSpace(raw[1 : len(raw)-1])
				r.hasResp = true
			}
		default:
			if key == "status" && !isNull(raw) {
				if s, ok := unquote(raw); ok {
					r.status, r.hasStatus = s, true
				}
			}
			r.fields = append(r.fields, kv{key, raw})
		}
		i = skipWS(b, ve)
		if i < len(b) && b[i] == ',' {
			i = skipWS(b, i+1)
		}
	}
	return r, nil
}

func isNull(v []byte) bool { return bytes.Equal(bytes.TrimSpace(v), []byte("null")) }

func (r *record) has(t string) bool {
	for _, c := range r.counted {
		if c == t {
			return true
		}
	}
	return false
}

var rejectTypes = map[string]bool{"0144": true, "0147": true, "0182": true}

func (r *record) setStatus(s string) { r.status, r.hasStatus, r.statusSet = s, true, true }

const (
	dAccepted = iota
	dRejected
	dExecuted
	dPending
)

func (r *record) apply(rtype, data, nowISO string, delta *[4]int) bool {
	oldPending := r.hasStatus && r.status == "pending"
	dup := false
	switch {
	case rtype == "0172":
		if r.has("0172") {
			dup = true
		} else {
			r.setStatus("accepted")
			r.counted = append(r.counted, "0172")
			delta[dAccepted]++
		}
	case rejectTypes[rtype]:
		if r.has(rtype) {
			dup = true
		} else {
			already := r.has("0144") || r.has("0147") || r.has("0182")
			r.setStatus("rejected")
			r.counted = append(r.counted, rtype)
			if !already {
				delta[dRejected]++
			}
		}
	case rtype == "0105":
		r.setStatus("executed")
		r.counted = append(r.counted, "0105")
		delta[dExecuted]++
	}
	if oldPending && r.status != "pending" {
		delta[dPending]--
	}
	if !dup {
		e := make([]byte, 0, 64+len(data)+len(rtype))
		e = append(e, `{"type":`...)
		e = appendJSONString(e, rtype)
		e = append(e, `,"data":`...)
		e = appendJSONString(e, data)
		e = append(e, `,"received_at":`...)
		e = appendJSONString(e, nowISO)
		e = append(e, '}')
		r.extra = append(r.extra, e)
		if r.setKeys == nil {
			r.setKeys = make(map[string][]byte, 3)
		}
		r.setKeys["response_type"] = appendJSONString(nil, rtype)
		r.setKeys["responded_at"] = appendJSONString(nil, nowISO)
	}
	return dup
}

const hexd = "0123456789abcdef"

// appendJSONString writes s as a JSON string.  Output decodes to exactly s (the stdlib/orjson both read it).
func appendJSONString(b []byte, s string) []byte {
	b = append(b, '"')
	start := 0
	for i := 0; i < len(s); {
		c := s[i]
		if c < utf8.RuneSelf {
			if c >= 0x20 && c != '"' && c != '\\' {
				i++
				continue
			}
			b = append(b, s[start:i]...)
			switch c {
			case '"', '\\':
				b = append(b, '\\', c)
			case '\n':
				b = append(b, '\\', 'n')
			case '\r':
				b = append(b, '\\', 'r')
			case '\t':
				b = append(b, '\\', 't')
			default:
				b = append(b, '\\', 'u', '0', '0', hexd[c>>4], hexd[c&0xf])
			}
			i++
			start = i
			continue
		}
		rn, size := utf8.DecodeRuneInString(s[i:])
		if rn == utf8.RuneError && size == 1 {
			b = append(b, s[start:i]...)
			b = append(b, `�`...)
			i += size
			start = i
			continue
		}
		i += size
	}
	b = append(b, s[start:]...)
	return append(b, '"')
}

func (r *record) encode() ([]byte, error) {
	size := 128 + len(r.respRaw)
	for _, f := range r.fields {
		size += len(f.key) + len(f.raw) + 4
	}
	for _, e := range r.extra {
		size += len(e) + 1
	}
	b := make([]byte, 0, size+len(r.counted)*8)
	b = append(b, '{')
	first := true
	sep := func() {
		if !first {
			b = append(b, ',')
		}
		first = false
	}
	written := map[string]bool{}
	for _, f := range r.fields {
		sep()
		b = appendJSONString(b, f.key)
		b = append(b, ':')
		switch {
		case f.key == "status" && r.statusSet:
			b = appendJSONString(b, r.status)
		case r.setKeys != nil && r.setKeys[f.key] != nil:
			b = append(b, r.setKeys[f.key]...)
			written[f.key] = true
		default:
			b = append(b, f.raw...)
		}
	}
	if r.statusSet && !hasField(r.fields, "status") {
		sep()
		b = append(b, `"status":`...)
		b = appendJSONString(b, r.status)
	}
	for k, v := range r.setKeys {
		if !hasField(r.fields, k) {
			sep()
			b = appendJSONString(b, k)
			b = append(b, ':')
			b = append(b, v...)
		}
	}
	sep()
	b = append(b, `"counted_types":[`...)
	for i, c := range r.counted {
		if i > 0 {
			b = append(b, ',')
		}
		b = appendJSONString(b, c)
	}
	b = append(b, `],"responses":[`...)
	b = append(b, r.respRaw...)
	for i, e := range r.extra {
		if i > 0 || len(r.respRaw) > 0 {
			b = append(b, ',')
		}
		b = append(b, e...)
	}
	b = append(b, `]}`...)
	return b, nil
}

func hasField(fs []kv, k string) bool {
	for _, f := range fs {
		if f.key == k {
			return true
		}
	}
	return false
}
