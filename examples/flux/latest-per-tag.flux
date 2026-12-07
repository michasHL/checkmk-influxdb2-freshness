// The query the special agent and the agent plugin run for a check with a tag key.
// Paste it into the InfluxDB Data Explorer (script editor) to see what Checkmk sees.
// Without a tag key the last two lines are: keep(columns: ["_time"]) |> group() |> max(column: "_time")
from(bucket: "metrics")
  |> range(start: -7d)
  |> filter(fn: (r) => r._measurement == "power")
  |> last()
  |> keep(columns: ["_time", "site"])
  |> group(columns: ["site"])
  |> max(column: "_time")
