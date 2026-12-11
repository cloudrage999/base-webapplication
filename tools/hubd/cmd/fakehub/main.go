// fakehub: a throughput-test MMTP hub that plays BOTH endpoints of a hub session, so the real Market Simulator app can be loaded
// end to end without the production hub or matching engine.
//
//	sender port   (-send-addr): the app sends DATA-MSG orders here; the hub answers SYNC-REQ (window ack), like the real hub.
//	receiver port (-recv-addr): the hub pushes ONE confirmation (type 0172, 289 bytes, LRfIntAdfMsg = the order's own 16-byte
//	                            internal id) per order it received, in order, with its own SYNC-REQ window, like the real hub.
//
// -engine-rate N  limits how many orders/s the fake "engine" turns into responses (0 = unlimited), to model the real engine
//                 (e.g. 5000) or to find the app's own ceiling (0).
// Memory is O(backlog): nothing but a 16-byte id per not-yet-answered order is kept (a million orders ~ 16 MB).
package main

import (
	"bufio"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"sync"
	"sync/atomic"
	"time"

	"marketsim/hubd/mmtp"
)

var (
	sendAddr   = flag.String("send-addr", "127.0.0.1:20010", "listen address of the order (sender) session")
	recvAddr   = flag.String("recv-addr", "127.0.0.1:20020", "listen address of the response (receiver) session")
	engineRate = flag.Int("engine-rate", 0, "orders/s the fake engine answers (0 = unlimited)")
	window     = flag.Int64("recv-window", 4000, "responses the hub keeps un-acked towards the receiver")
	respSize   = flag.Int("resp-size", 289, "app_data size of each response (SLE-0172 = 289)")
	ackDelay   = flag.Duration("ack-latency", 0, "delay before each SYNC-ACK on the order side")
	once       = flag.Bool("exit-when-idle", false, "exit after the order flow has been idle (everything answered) for -idle-secs, printing a summary")
	idleSecs   = flag.Int("idle-secs", 3, "seconds of silence that count as idle for -exit-when-idle")

	ordersIn   atomic.Int64 // DATA-MSGs received on the order side
	respOut    atomic.Int64 // DATA-MSGs written on the response side
	respAcked  atomic.Int64 // last seq the receiver acknowledged
	seqErrors  atomic.Int64
	firstOrder atomic.Int64 // unix nanos
	lastOrder  atomic.Int64
	firstResp  atomic.Int64
	lastResp   atomic.Int64
	pending    = make(chan [16]byte, 8<<20) // orders waiting to be turned into responses
)

func now() int64 { return time.Now().UnixNano() }

func readFrames(c net.Conn, fn func(typ, size int, body []byte)) {
	defer c.Close()
	r := bufio.NewReaderSize(c, 1<<20)
	hdr := make([]byte, mmtp.HeaderLen)
	buf := make([]byte, 0, 16<<10)
	for {
		if _, err := io.ReadFull(r, hdr); err != nil {
			return
		}
		size, err := mmtp.FrameSize(hdr)
		if err != nil {
			return
		}
		typ, _ := mmtp.FrameType(hdr)
		n := size - mmtp.HeaderLen
		if cap(buf) < n {
			buf = make([]byte, n)
		}
		buf = buf[:n]
		if _, err := io.ReadFull(r, buf); err != nil {
			return
		}
		fn(typ, size, buf[:n-1])
	}
}

// ---- order side ----------------------------------------------------------------------------------------------------
func serveOrders(c net.Conn) {
	if tc, ok := c.(*net.TCPConn); ok {
		tc.SetNoDelay(true)
	}
	var wmu sync.Mutex
	write := func(typ int, body []byte) { wmu.Lock(); c.Write(mmtp.Frame(nil, typ, body)); wmu.Unlock() }
	var last int64
	readFrames(c, func(typ, size int, body []byte) {
		switch typ {
		case mmtp.TConnReq:
			write(mmtp.TConnAck, []byte(string(body[15:31])))
			write(mmtp.TStartReq, []byte(mmtp.PadRight("", 24)))
		case mmtp.TStartAck:
			if n, err := atoi(body[:8]); err == nil {
				last = n - 1
			}
		case mmtp.TData:
			seq, _, app, err := mmtp.ParseDataBody(body)
			if err != nil {
				seqErrors.Add(1)
				return
			}
			if seq != last+1 {
				seqErrors.Add(1)
			}
			last = seq
			var id [16]byte
			copy(id[:], app)
			pending <- id
			if ordersIn.Add(1) == 1 {
				firstOrder.Store(now())
			}
			lastOrder.Store(now())
		case mmtp.TSyncReq:
			seq := last
			if *ackDelay > 0 {
				go func() { time.Sleep(*ackDelay); write(mmtp.TSyncAck, mmtp.SyncAckBody(seq, "")) }()
			} else {
				write(mmtp.TSyncAck, mmtp.SyncAckBody(seq, ""))
			}
		}
	})
}

// ---- response side ---------------------------------------------------------------------------------------------------
func serveResponses(c net.Conn) {
	if tc, ok := c.(*net.TCPConn); ok {
		tc.SetNoDelay(true)
	}
	var wmu sync.Mutex
	w := bufio.NewWriterSize(c, 256<<10)
	var started atomic.Bool
	go readFrames(c, func(typ, size int, body []byte) {
		switch typ {
		case mmtp.TConnReq:
			wmu.Lock(); w.Write(mmtp.Frame(nil, mmtp.TConnAck, []byte(string(body[15:31])))); w.Flush(); wmu.Unlock()
		case mmtp.TStartReq:
			wmu.Lock(); w.Write(mmtp.Frame(nil, mmtp.TStartAck, mmtp.StartAckBody(1, string(body[:24])))); w.Flush(); wmu.Unlock()
			started.Store(true)
		case mmtp.TSyncAck:
			if n, err := atoi(body[:8]); err == nil {
				respAcked.Store(n)
			}
		}
	})
	for !started.Load() {
		time.Sleep(5 * time.Millisecond)
	}
	admin := make([]byte, 128)
	app := make([]byte, *respSize)
	var seq int64
	var frame []byte
	var tick *time.Ticker
	if *engineRate > 0 {
		tick = time.NewTicker(10 * time.Millisecond)
		defer tick.Stop()
	}
	credit := 0.0
	for {
		id := <-pending
		if tick != nil { // token bucket, refilled every 10 ms
			for credit < 1 {
				<-tick.C
				credit += float64(*engineRate) / 100
				if credit > float64(*engineRate)/10 {
					credit = float64(*engineRate) / 10
				}
			}
			credit--
		}
		for seq-respAcked.Load() >= *window { // hub-side window: wait for the app's SYNC-ACK
			wmu.Lock(); w.Write(mmtp.Frame(nil, mmtp.TSyncReq, nil)); w.Flush(); wmu.Unlock()
			time.Sleep(200 * time.Microsecond)
		}
		seq++
		for i := range admin {
			admin[i] = ' '
		}
		copy(admin, "M0")
		copy(admin[2:26], fmt.Sprintf("%024d", seq))
		for i := range app {
			app[i] = ' '
		}
		copy(app, id[:])
		copy(app[16:], "0172")
		frame = mmtp.AppendData(frame[:0], seq, admin, app)
		wmu.Lock()
		if _, err := w.Write(frame); err != nil {
			wmu.Unlock()
			return
		}
		if seq%(*window/2) == 0 { // ask for an ack at half window, like the real hub's sender role
			w.Write(mmtp.Frame(nil, mmtp.TSyncReq, nil))
		}
		if len(pending) == 0 {
			w.Flush()
		}
		wmu.Unlock()
		if respOut.Add(1) == 1 {
			firstResp.Store(now())
		}
		lastResp.Store(now())
	}
}

func atoi(b []byte) (int64, error) {
	var n int64
	for _, ch := range b {
		if ch < '0' || ch > '9' {
			return 0, fmt.Errorf("bad")
		}
		n = n*10 + int64(ch-'0')
	}
	return n, nil
}

func listen(addr string, h func(net.Conn)) {
	l, err := net.Listen("tcp", addr)
	if err != nil {
		fmt.Println("listen", addr, err)
		os.Exit(1)
	}
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			go h(c)
		}
	}()
}

func main() {
	flag.Parse()
	listen(*sendAddr, serveOrders)
	listen(*recvAddr, serveResponses)
	fmt.Printf("fakehub: orders on %s, responses on %s, engine-rate=%d, recv-window=%d\n", *sendAddr, *recvAddr, *engineRate, *window)
	var po, pr int64
	idle := 0
	for range time.Tick(time.Second) {
		o, r := ordersIn.Load(), respOut.Load()
		fmt.Printf("orders_in=%d (+%d/s)  responses_out=%d (+%d/s)  backlog=%d  acked=%d  seq_errors=%d\n", o, o-po, r, r-pr, len(pending), respAcked.Load(), seqErrors.Load())
		if o > 0 && o == po && r == pr && len(pending) == 0 {
			idle++
		} else {
			idle = 0
		}
		po, pr = o, r
		if *once && idle >= *idleSecs {
			break
		}
	}
	s := func(a, b *atomic.Int64, n int64) float64 {
		d := float64(b.Load()-a.Load()) / 1e9
		if d <= 0 {
			return 0
		}
		return float64(n) / d
	}
	fmt.Printf("SUMMARY orders=%d responses=%d  avg order rate=%.0f/s  avg response rate=%.0f/s\n", ordersIn.Load(), respOut.Load(),
		s(&firstOrder, &lastOrder, ordersIn.Load()), s(&firstResp, &lastResp, respOut.Load()))
}
