package main

import (
	"encoding/json"
	"math/rand/v2"
	"os"
	"strings"
	"testing"
)

type goldenCase struct {
	Name          string    `json:"name"`
	Meta          Meta      `json:"meta"`
	Sides         string    `json:"sides"`
	Qty           []float64 `json:"qty"`
	Price         []float64 `json:"price"`
	Stop          []float64 `json:"stop"`
	CounterOffset int       `json:"counter_offset"`
	Lines         []string  `json:"lines"`
	Warnings      []string  `json:"warnings"`
}

func TestMatchesPythonByteForByte(t *testing.T) {
	raw, err := os.ReadFile("testdata/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []goldenCase
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			e := NewEncoder(c.Meta, rand.New(rand.NewPCG(1, 2)))
			lines, warns, err := e.Build(Chunk{Sides: c.Sides, Qty: c.Qty, Price: c.Price, Stop: c.Stop, CounterOffset: c.CounterOffset})
			if err != nil {
				t.Fatal(err)
			}
			if len(lines) != len(c.Lines) {
				t.Fatalf("got %d lines want %d", len(lines), len(c.Lines))
			}
			for i := range lines {
				if lines[i] != c.Lines[i] {
					t.Fatalf("line %d differs:\n go: %q\n py: %q", i, lines[i], c.Lines[i])
				}
			}
			if len(warns) != len(c.Warnings) || (len(warns) > 0 && warns[0] != c.Warnings[0]) {
				t.Fatalf("warnings differ: go=%v py=%v", warns, c.Warnings)
			}
		})
	}
}

func BenchmarkBuild(b *testing.B) {
	m := Meta{QtyBound: map[string]*float64{}, PriceDecimals: 2, PriceQtick: 1, StopPriceDecimals: 2, StopPriceQtick: 1, ISIN: "FR0000120073",
		DateStr: "20261021", DatetimeStr: "20261021093000", Overrides: map[string]string{}, AccountsPool: []string{"ABC0000000000001", "ABC0000000000002", "XYZ0000000000001"}, NamePrefix: "ORD"}
	n := 5000
	c := Chunk{Sides: "", Qty: make([]float64, n), Price: make([]float64, n), Stop: make([]float64, n)}
	for i := 0; i < n; i++ {
		c.Sides += "A"
		c.Qty[i], c.Price[i] = 100+float64(i%50), 10.25
	}
	e := NewEncoder(m, rand.New(rand.NewPCG(1, 2)))
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if _, _, err := e.Build(c); err != nil {
			b.Fatal(err)
		}
	}
	b.ReportMetric(float64(n)*float64(b.N)/b.Elapsed().Seconds(), "orders/s")
}

// With an account plan the encoder uses exactly the dealt clients (no random pick).
func TestBuildUsesAccountPlan(t *testing.T) {
	m := Meta{Overrides: map[string]string{}, AccountsPool: []string{"AAA0001", "BBB0002"}, ISIN: "IRO1TEST0001", DateStr: "20261122", DatetimeStr: "20261122101010"}
	e := NewEncoder(m, rand.New(rand.NewPCG(1, 2)))
	c := Chunk{Sides: "AV", Qty: []float64{1, 1}, Price: []float64{100, 100}, Stop: []float64{0, 0}, Acct: []string{"BBB0002", "AAA0001"}}
	lines, _, err := e.Build(c)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(lines[0], "BBB0002") || !strings.Contains(lines[1], "AAA0001") {
		t.Fatalf("plan not used: %q / %q", lines[0][:60], lines[1][:60])
	}
}
