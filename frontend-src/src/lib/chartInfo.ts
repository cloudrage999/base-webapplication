/** One short explanation per chart / gauge, shown in the (i) in its corner: what it shows, and what to take from it.
 *  Keyed by the chart id (ChartFrame ids and the monitoring tiles); `chartInfo` also matches by prefix. Keep each text to two sentences. */
const INFO: Record<string, string> = {
  'orders:distribution': 'Share of your orders by outcome: accepted, rejected, executed or still pending. A growing red slice means the hub is refusing orders; read the reject reasons in the table below.',
  'orders:distribution-bars': 'The same outcomes as bars, so small slices are easy to compare. Rejected should stay near zero.',
  'orders:flow': 'Orders sent and answered over time. The two lines should rise together; a widening gap means the hub or engine is falling behind.',
  'marketview:liquidity': 'How much quantity is waiting at each price: buyers on one side, sellers on the other, meeting at the middle price. Steep walls are strong support or resistance; a wide empty gap means a wide spread.',
  'tl:mon:latency': 'How long the hub takes to answer, per second. p50 is the typical answer, p99 the slow tail. Rising p99 with flat p50 means occasional stalls, both rising means the hub or engine is saturated.',
  'tl:mon:throughput': 'Messages per second leaving the app (sent) and coming back (received). If sent stays high while received is lower, the hub or engine is the bottleneck, not this app.',
  'tl:replay:rate': 'Orders sent per second during the recording. Shows the bursts and pauses that will be repeated when you run it again.',
  'tl:replay:results': 'What the hub answered each second: accepted, rejected, executed. Use it to see when rejections started.',
  'tl:replay:latency': 'Response delay per second (p50 typical, p99 slow tail). Spikes line up with the bursts in the first chart.',
  'tl:replay:server': 'How busy this application was (event-loop lag). If it stays low, delays came from the hub, not from the app.',
  'tl:replay:overlay': 'Run A and run B drawn on the same seconds. Where the lines separate, the two runs behaved differently.',
  'tl:cmp:overlay': 'All chosen runs on one time axis. The more the lines differ, the bigger the change between builds.',
  'tl:cmp:run': 'This run alone, on the same scale as the others, so you can see where it departs.',
  'tl:trend:latency': 'Response delay of the same scenario, run after run. A steady climb is a slow regression; a single jump points at one build.',
  'tl:trend:receive': 'Responses per second received, run after run. A falling line means the system is getting slower at the same load.',
  'ring:Host CPU': 'Share of the server CPU in use. Above 85% the app will start to queue work.',
  'ring:Host RAM': 'Share of the server memory in use. Above 85% risks the system killing a service.',
  'ring:Disk /': 'Share of the main disk in use. Backups and logs fill it; above 85% clean up or enlarge it.',
  'ring:Redis memory': 'Redis holds live sessions and order data in memory. Near its limit new sends are refused instead of failing half-way.',
  'kpi:Response delay p50': 'Typical time from sending an order to its answer. Lower is better; compare it with p99.',
  'kpi:Response delay p99': 'The slowest 1 in 100 answers. A big gap to p50 means uneven service.',
  'kpi:Unanswered': 'Orders sent that have no answer yet. It should fall to zero after a burst; if it only grows, the hub is not answering.',
  'kpi:Rejects': 'Orders the hub refused. A few are normal for invalid orders; a sudden rise points at bad input or a hub rule.',
  'kpi:Hub ack p99 (send path)': 'How fast the hub accepts what you send. The send rate is roughly the window size divided by this, so a slow hub caps your speed.',
  'sec:Throughput & latency': 'Send and receive speed of the whole system with a short history line. Read it together with the hub delay above.',
  'sec:Data stores & queues': 'Health of the supporting services. A response queue that keeps growing means the app cannot keep up with the hub; a red Redpanda or Redis tile needs attention first.',
  'sec:Containers': 'Every service container: running state, CPU, memory against its limit, throttling and restarts. Restarts or throttling are the signs to look at.',
  'sec:Per user': 'Who is generating traffic right now, with their own speed and acknowledgement times.',
  'sec:Your hub session': 'Your own session only: delay and speed per second for the last five minutes. Use Reset to start a clean window before a test.',
  'sec:Delay distribution': 'How many answers fell into each delay band. One tall bar on the left is healthy; a long tail to the right means slow outliers.',
  'sec:By message kind': 'The same delay numbers split by response type.',
  'mv:spread': 'The gap between best ask and best bid in basis points (1 bp = 0.01 %), over everything seen since the instrument was loaded. A narrow spread means a liquid book. 3D draws it as a ribbon.',
  'mv:pressure': 'Total resting quantity on the buy side (green) against the sell side (red) over time. When one side keeps growing, the book is leaning that way. 3D shows the two sides as ribbons side by side.',
  'mv:profile': 'Resting quantity at the price levels nearest the middle: green bars are buys, red bars are sells. Long bars are walls the price has to push through. 3D shows the biggest levels as columns.',
  'mv:price': 'Last price, best bid and best ask since you loaded the instrument. The gap between bid and ask is the spread. 3D shows them as three ribbons side by side.',
  'mv:candles': 'The last price seen in each period as candles: green closed higher than it opened, red lower. The thin line is a 5-period average.',
  'mv:heat': 'Where quantity rested, minute by minute: brighter is more quantity, green bids, red asks. 3D turns it into a landscape: price left to right, time front to back, height = quantity.',
  'mv:holders': 'Who holds the book: the size of each tile or bar is the quantity that client has resting. Without a client column it shows price levels instead.',
  'dash:traffic': 'Messages per second over the last minute: sent to the hub and received back. Both flat at zero means nothing is running.',
  'dash:topology': 'Sender, hub and receiver with the live traffic between them. The thicker the stream, the more messages per second; grey means idle, red means down.',
}

/** Longest matching key wins: "tl:replay:overlay:rate" finds "tl:replay:overlay". */
export function chartInfo(id: string): string | undefined {
  if (INFO[id]) return INFO[id]
  let best: string | undefined
  for (const k of Object.keys(INFO)) if (id.startsWith(k) && (!best || k.length > best.length)) best = k
  return best ? INFO[best] : undefined
}
