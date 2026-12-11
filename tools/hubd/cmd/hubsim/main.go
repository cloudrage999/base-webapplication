// hubsim: a stand-alone MMTP hub for end-to-end tests and demos (hubd <-> Python backend).
//
//	hubsim -mode consume -addr 127.0.0.1:20010 -ack-latency 2ms     # accepts orders (sender side)
//	hubsim -mode feed    -addr 127.0.0.1:20020 -rate 50             # pushes responses (receiver side)
//
// Prints one stats line per second.
package main

import (
	"flag"
	"fmt"
	"net"
	"os"
	"time"

	"marketsim/hubd/internal/hubsim"
)

func main() {
	mode := flag.String("mode", "consume", "consume | feed")
	addr := flag.String("addr", "127.0.0.1:0", "listen address")
	lat := flag.Duration("ack-latency", 0, "delay before each SYNC-ACK (consume)")
	rate := flag.Int("rate", 10, "responses per second pushed to the client (feed)")
	flag.Parse()

	m := hubsim.ModeConsume
	if *mode == "feed" {
		m = hubsim.ModeFeed
	}
	h := hubsim.StartOn(m, *addr)
	h.AckLatency = *lat
	host, port, _ := net.SplitHostPort(h.Addr())
	fmt.Printf("hubsim %s listening on %s:%s\n", *mode, host, port)
	os.Stdout.Sync()

	go func() {
		if m != hubsim.ModeFeed {
			return
		}
		i := 0
		for range time.Tick(time.Second / time.Duration(max(*rate, 1))) {
			if !h.Connected() {
				continue
			}
			i++
			h.Push(fmt.Sprintf("%06d", i), []byte(fmt.Sprintf("%016d0172 response payload %d", i, i)))
		}
	}()
	var prev int
	for range time.Tick(time.Second) {
		st := h.Stat()
		fmt.Printf("received=%d (+%d) seq_errors=%d sync_reqs=%d max_outstanding=%d\n", len(st.Received), len(st.Received)-prev, st.SeqErrors, st.SyncReqs, st.MaxOutstanding)
		prev = len(st.Received)
	}
}
