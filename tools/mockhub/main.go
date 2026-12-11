// mockhub: a minimal MMTP hub for the SENDER side (client sends DATA-MSG, hub answers SYNC-REQ).
//
// Purpose: measure the real client WITHOUT the production hub:
//   - -ack-latency  models the hub's SYNC-ACK delay. Max rate per session ~= window / (2 * latency)
//     (a SYNC-REQ goes out at half window), so this reproduces the "window-bound" regime.
//   - -ack-latency 0 removes the hub from the equation: what is left is the client's own CPU cost.
//
// Frame (copied from mmtp_session.py): STX | size(4 ascii, whole frame) | type(2 ascii) | body | ETX
package main

import (
	"bufio"
	"flag"
	"fmt"
	"io"
	"net"
	"strconv"
	"sync/atomic"
	"time"
)

const (
	stx, etx                  = 0x02, 0x03
	tConnReq, tConnAck        = 10, 11
	tStartReq, tStartAck      = 20, 21
	tData, tSyncReq, tSyncAck = 23, 24, 25
	tHeartbeat                = 99
)

var (
	addr    = flag.String("addr", "127.0.0.1:20010", "listen address")
	latency = flag.Duration("ack-latency", 0, "delay before each SYNC-ACK")
	total   atomic.Int64
	synced  atomic.Int64
)

func frame(t int, body []byte) []byte {
	f := make([]byte, 0, 8+len(body))
	f = append(f, stx)
	f = append(f, fmt.Sprintf("%04d%02d", 8+len(body), t)...)
	f = append(f, body...)
	return append(f, etx)
}

func pad(s string, n int) string {
	for len(s) < n {
		s += " "
	}
	return s[:n]
}

func serve(c net.Conn) {
	defer c.Close()
	r := bufio.NewReaderSize(c, 1<<20)
	w := bufio.NewWriterSize(c, 1<<16)
	var last int64
	out := make(chan []byte, 1024)
	go func() { // single writer: keeps frames whole
		for f := range out {
			w.Write(f)
			if len(out) == 0 {
				w.Flush()
			}
		}
	}()
	defer close(out)
	hdr := make([]byte, 7)
	for {
		if _, err := io.ReadFull(r, hdr); err != nil {
			return
		}
		size, err := strconv.Atoi(string(hdr[1:5]))
		if err != nil || size < 8 {
			return
		}
		typ, _ := strconv.Atoi(string(hdr[5:7]))
		body := make([]byte, size-7) // body + ETX
		if _, err := io.ReadFull(r, body); err != nil {
			return
		}
		body = body[:len(body)-1]
		switch typ {
		case tConnReq:
			// CONX-ACK old format: 16 option chars (CHECK_SEQ echoed back is enough for the client)
			out <- frame(tConnAck, []byte("0000000000000000"))
			out <- frame(tStartReq, []byte(pad("", 24))) // hub asks the sender to start
		case tStartAck:
			// nextSeq(8)+msgid(24); data starts at nextSeq
			if n, err := strconv.Atoi(string(body[:8])); err == nil {
				last = int64(n - 1)
			}
		case tData:
			if n, err := strconv.Atoi(string(body[:8])); err == nil {
				last = int64(n)
			}
			total.Add(1)
		case tSyncReq:
			seq := last
			go func() {
				if *latency > 0 {
					time.Sleep(*latency)
				}
				synced.Store(seq)
				out <- frame(tSyncAck, []byte(fmt.Sprintf("%08d%s", seq, pad("", 24))))
			}()
		case tHeartbeat:
		}
	}
}

func main() {
	flag.Parse()
	l, err := net.Listen("tcp", *addr)
	if err != nil {
		panic(err)
	}
	fmt.Println("mockhub listening on", *addr, "ack-latency", *latency)
	go func() {
		var prev int64
		for range time.Tick(time.Second) {
			t := total.Load()
			fmt.Printf("hub received total=%d rate=%d/s\n", t, t-prev)
			prev = t
		}
	}()
	for {
		c, err := l.Accept()
		if err != nil {
			return
		}
		if tc, ok := c.(*net.TCPConn); ok {
			tc.SetNoDelay(true)
		}
		go serve(c)
	}
}
