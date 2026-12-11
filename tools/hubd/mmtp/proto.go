// Package mmtp is a Go port of backend/app/mmtp_service/mmtp_session.py (MMTP v2.17 client side).
//
// Frame:  STX | size(4 ascii, WHOLE frame incl. STX/ETX) | type(2 ascii) | body | ETX
//
// This file is the pure wire format (no I/O) so it can be tested byte-for-byte against the Python
// implementation (testdata/golden.json, produced by gen_golden.py from the real Python code).
package mmtp

import (
	"errors"
	"fmt"
	"strconv"
)

const (
	STX = 0x02
	ETX = 0x03

	HeaderLen = 7 // STX + size(4) + type(2)
	Overhead  = 8 // header + ETX

	UsernameLen = 11
	PasswordLen = 8
	VersionLen  = 4
	OptionsLen  = 16
	SeqLen      = 8
	MsgIDLen    = 24
	ReasonLen   = 2

	Version = 217

	AdminMax = 256
	AppMax   = 9500

	// DATA-MSG protocol bytes around admin+app: header(7)+seq(8)+adminLen(4)+appLen(4)+ETX(1)
	DataOverhead = 24

	OldCnxAckSize = 24
	NewCnxAckSize = 124
	StartReqSize  = 32
	StartAckSize  = 40
	StartNackSize = 34
	SyncAckSize   = 40
	DcnxReqSize   = 18

	StartWithNext = "START WITH NEXT MESSAGE!"
)

// Message types.
const (
	TConnReq   = 10
	TConnAck   = 11
	TConnNack  = 12
	TDcnxReq   = 13
	TDcnxAck   = 14
	TStartReq  = 20
	TStartAck  = 21
	TStartNack = 22
	TData      = 23
	TSyncReq   = 24
	TSyncAck   = 25
	TError     = 90
	TService   = 93
	THeartbeat = 99
)

// Options (index into the 16-char options field).
const (
	OptEncrypt = iota
	OptCheckSeq
	OptVerifyDecryption
	OptCompress
	OptBinaryData
	OptKeepBinaryUnchanged
	OptBinaryAdminData
)

// Error indicator types.
const (
	ErrSeqInconsistency = 1
	ErrSeqAlreadyRecv   = 2
	ErrFieldInvalid     = 3
	ErrOutOfContext     = 4
	ErrInvalidMessage   = 5
)

// Disconnection reasons.
const DcnxNormal = 1

var ErrBadFrame = errors.New("mmtp: malformed frame")

// Frame appends one framed message to dst and returns it.
func Frame(dst []byte, typ int, body []byte) []byte {
	size := Overhead + len(body)
	dst = append(dst, STX)
	dst = append(dst, digits(size, 4)...)
	dst = append(dst, digits(typ, 2)...)
	dst = append(dst, body...)
	return append(dst, ETX)
}

// digits renders n as zero-padded decimal of exactly w chars (like Python's f"{n:0{w}d}", which
// does NOT truncate; callers keep values in range, and Frame size is bounded by AdminMax+AppMax).
func digits(n, w int) []byte {
	s := strconv.Itoa(n)
	for len(s) < w {
		s = "0" + s
	}
	return []byte(s)
}

// PadRight is str.ljust(n)[:n] for ASCII.
func PadRight(s string, n int) string {
	if len(s) >= n {
		return s[:n]
	}
	b := make([]byte, n)
	copy(b, s)
	for i := len(s); i < n; i++ {
		b[i] = ' '
	}
	return string(b)
}

// ConnReqBody: username(11) | version(4) | options(16) | password(8). CHECK_SEQ is always requested.
func ConnReqBody(user, pass string, opts ...int) []byte {
	o := []byte("0000000000000000")
	o[OptCheckSeq] = '1'
	for _, i := range opts {
		if i >= 0 && i < OptionsLen {
			o[i] = '1'
		}
	}
	b := make([]byte, 0, 39)
	b = append(b, PadRight(user, UsernameLen)...)
	b = append(b, digits(Version, VersionLen)...)
	b = append(b, o...)
	b = append(b, PadRight(pass, PasswordLen)...)
	return b
}

func StartReqBody(msgID string, withNext bool) []byte {
	switch {
	case withNext:
		return []byte(StartWithNext)
	default:
		return []byte(PadRight(msgID, MsgIDLen))
	}
}

func StartAckBody(nextSeq int64, msgID string) []byte {
	return append(digits64(nextSeq, SeqLen), PadRight(msgID, MsgIDLen)...)
}

func SyncAckBody(lastSeq int64, lastMsgID string) []byte {
	return append(digits64(lastSeq, SeqLen), PadRight(lastMsgID, MsgIDLen)...)
}

func DcnxReqBody(reason int, lastSeq int64) []byte {
	return append(digits(reason, 2), digits64(lastSeq, SeqLen)...)
}

func DcnxAckBody(seq int64) []byte { return digits64(seq, SeqLen) }

func digits64(n int64, w int) []byte {
	s := strconv.FormatInt(n, 10)
	for len(s) < w {
		s = "0" + s
	}
	return []byte(s)
}

// ErrorBody: type(2) sub(2) seq(8) refusedLen(4) refused.
func ErrorBody(typ, sub int, seq int64, refused []byte) []byte {
	b := append(digits(typ, 2), digits(sub, 2)...)
	b = append(b, digits64(seq, SeqLen)...)
	b = append(b, digits(len(refused), 4)...)
	return append(b, refused...)
}

func ServiceBody(kind string, data []byte) []byte {
	b := []byte(PadRight(kind, 4))
	b = append(b, digits(len(data), 4)...)
	return append(b, data...)
}

// AppendData appends a complete DATA-MSG frame. seq is the (already incremented) sequence number.
func AppendData(dst []byte, seq int64, admin, app []byte) []byte {
	size := DataOverhead + len(admin) + len(app)
	dst = append(dst, STX)
	dst = append(dst, digits(size, 4)...)
	dst = append(dst, '2', '3')
	dst = append(dst, digits64(seq, SeqLen)...)
	dst = append(dst, digits(len(admin), 4)...)
	dst = append(dst, digits(len(app), 4)...)
	dst = append(dst, admin...)
	dst = append(dst, app...)
	return append(dst, ETX)
}

// ParseDataBody decodes a DATA-MSG body (everything between the header and ETX).
func ParseDataBody(body []byte) (seq int64, admin, app []byte, err error) {
	if len(body) < 16 {
		return 0, nil, nil, fmt.Errorf("%w: data body %d < 16", ErrBadFrame, len(body))
	}
	seq, e1 := atoi64(body[0:8])
	al, e2 := atoi64(body[8:12])
	pl, e3 := atoi64(body[12:16])
	if e1 != nil || e2 != nil || e3 != nil {
		return 0, nil, nil, fmt.Errorf("%w: data header fields", ErrBadFrame)
	}
	if al > AdminMax || al < 0 {
		return 0, nil, nil, fmt.Errorf("%w: admin_len %d", ErrBadFrame, al)
	}
	if pl > AppMax || pl < 0 {
		return 0, nil, nil, fmt.Errorf("%w: app_len %d", ErrBadFrame, pl)
	}
	if int64(len(body)) != 16+al+pl {
		return 0, nil, nil, fmt.Errorf("%w: data length mismatch", ErrBadFrame)
	}
	return seq, body[16 : 16+al], body[16+al:], nil
}

// atoi64 is strict (ASCII digits only), unlike strconv which accepts signs.
func atoi64(b []byte) (int64, error) {
	if len(b) == 0 {
		return 0, ErrBadFrame
	}
	var n int64
	for _, c := range b {
		if c < '0' || c > '9' {
			return 0, ErrBadFrame
		}
		n = n*10 + int64(c-'0')
	}
	return n, nil
}

// FrameSize parses the 4-digit size field of a header (hdr must hold >= 5 bytes starting at STX).
func FrameSize(hdr []byte) (int, error) {
	n, err := atoi64(hdr[1:5])
	if err != nil || n < Overhead {
		return 0, ErrBadFrame
	}
	return int(n), nil
}

// FrameType parses the type field.
func FrameType(hdr []byte) (int, error) {
	n, err := atoi64(hdr[5:7])
	return int(n), err
}

// M0Admin builds the 128-byte M0 admin header exactly like DynamicMMTPSender.create_m0_admin_data.
// counter is the message-id counter (1..999999); sendTime is the 12-char MMDDHHmmsscc stamp.
func M0Admin(counter int, sendTime, broker string) (admin []byte, msgID string) {
	admin = make([]byte, 128)
	for i := range admin {
		admin[i] = ' '
	}
	copy(admin[0:2], "M0")
	msgID = string(digits(counter, 6))
	copy(admin[2:26], PadRight(msgID, MsgIDLen))
	copy(admin[26:38], PadRight(sendTime, 12))
	copy(admin[67:70], PadRight(broker, 3))
	return admin, msgID
}

// BrokerFromApp mirrors extract_broker_from_app_data ("001" when unknown).
func BrokerFromApp(app []byte) string {
	if len(app) < 20 {
		return "001"
	}
	var s, e int
	switch trimSpace(string(app[16:20])) {
	case "0001", "0002":
		s, e = 103, 106
	case "0003":
		s, e = 34, 37
	default:
		return "001"
	}
	if len(app) < e {
		return "001"
	}
	return trimSpace(string(app[s:e]))
}

func trimSpace(s string) string {
	i, j := 0, len(s)
	for i < j && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r') {
		i++
	}
	for j > i && (s[j-1] == ' ' || s[j-1] == '\t' || s[j-1] == '\n' || s[j-1] == '\r') {
		j--
	}
	return s[i:j]
}
