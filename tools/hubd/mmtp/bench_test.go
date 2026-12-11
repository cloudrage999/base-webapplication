package mmtp_test

import (
	"context"
	"testing"
	"time"

	"marketsim/hubd/internal/hubsim"
	"marketsim/hubd/mmtp"
)

// BenchmarkSend reports orders/s through the full stack (framing, window, SYNC) against the in-process hub.
func BenchmarkSend(b *testing.B) {
	for _, lat := range []time.Duration{0, 2 * time.Millisecond} {
		b.Run("ack-latency="+lat.String(), func(b *testing.B) {
			h := hubsim.Start(hubsim.ModeConsume)
			h.AckLatency = lat
			defer h.Close()
			s := mmtp.New(mmtp.Config{Addr: h.Addr(), Username: "B", Password: "p", Role: mmtp.RoleSender, WindowSize: 4000}, mmtp.Callbacks{})
			if err := s.Connect(context.Background()); err != nil {
				b.Fatal(err)
			}
			defer s.Close()
			batch := make([]mmtp.Order, 500)
			for i := range batch {
				batch[i] = order(i + 1)
			}
			b.ResetTimer()
			sent := 0
			for sent < b.N {
				n := len(batch)
				if b.N-sent < n {
					n = b.N - sent
				}
				got, err := s.SendAll(context.Background(), batch[:n])
				if err != nil {
					b.Fatal(err)
				}
				sent += got
			}
			b.ReportMetric(float64(sent)/b.Elapsed().Seconds(), "orders/s")
		})
	}
}
