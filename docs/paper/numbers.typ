// Every number of the paper that comes from an experiment is worked out here, from the published files.

#let table-of(path) = csv("../../data/results/" + path, row-type: dictionary)
#let entry(name) = json("../../benchmark/results/cuts/" + name + ".json")
#let forecaster(name) = json("../../benchmark/results/promises/" + name + ".json")

#let col(rows, name) = rows.map(r => float(r.at(name)))
#let total(numbers) = numbers.sum(default: 0.0)
#let mean(numbers) = total(numbers) / numbers.len()
#let most(rows, name) = calc.max(..col(rows, name))
#let kept(rows) = rows.filter(r => r.kept == "1").len()

// 12345.6 as 12,346; with digits: 1 as 12,345.6.
#let show-number(x, digits: 0) = {
  let text = str(calc.round(calc.abs(x), digits: digits))
  let parts = text.split(".")
  let whole = parts.at(0)
  let out = ""
  for (i, digit) in whole.clusters().enumerate() {
    if i > 0 and calc.rem(whole.len() - i, 3) == 0 { out += "," }
    out += digit
  }
  if digits > 0 {
    let rest = if parts.len() > 1 { parts.at(1) } else { "" }
    out += "." + rest + "0" * (digits - rest.len())
  }
  if x < 0 and out.contains(regex("[1-9]")) { "−" + out } else { out }
}
#let percent(x, digits: 0) = show-number(100 * x, digits: digits) + "%"
#let times(x, digits: 2) = show-number(x, digits: digits) + "×"

// Events of the benchmark without a surprise: "answers", or "trains, 30%".
#let plain-events(name, kind) = entry(name).each.filter(e => e.event.starts-with(kind) and e.event.split(", ").len() == 3)
#let by-kind(name, kind) = mean(plain-events(name, kind).map(e => e.score))
#let slowest(name, kind) = calc.max(..plain-events(name, kind).map(e => e.urgent_slowdown))

// One hundred and ninety-eight promises, each called and carried out.
#let events = table-of("grid-events.csv")
#let events-of(minutes) = events.filter(r => r.minutes == str(minutes))
#let share-of-perfect(rows) = {
  total(rows.map(r => float(r.usual) - float(r.promised))) / total(rows.map(r => float(r.usual) - float(r.possible)))
}
#let late = events.filter(r => float(r.reached_after) > 60)

#let settled = table-of("settlement.csv").map(r => (
  pjm: calc.abs(float(r.pjm) / float(r.truth) - 1),
  monitor: calc.abs(float(r.monitor) / float(r.truth) - 1),
))

#let planned = table-of("planning-events.csv")
#let postponed(plan, cut) = total(col(planned.filter(r => r.plan == plan and r.cut == cut), "postponed_gpu_hours"))
#let cooling = table-of("cooling-events.csv")
#let battery = table-of("battery-events.csv")
#let training = table-of("training-events.csv")

#let pool = table-of("pool-promises.csv").filter(r => float(r.failing) == 0)
#let pool-gain = total(col(pool, "together_cut")) / total(col(pool, "separate_cut")) - 1
#let pooled-events = table-of("pool-events.csv")

#let lines = table-of("overload-events.csv")
#let failures = total(col(lines, "failures"))
#let left-overloaded = total(col(lines, "overloads_without"))
#let left-with-ebb = total(col(lines, "overloads_after_a_minute"))
#let overload-places = lines.map(r => r.station).dedup().len()

#let hosting = table-of("hosting-capacity.csv")
#let places = hosting.map(r => r.station).dedup()
#let size-at(station, cut) = calc.min(..col(hosting.filter(r => r.station == station and float(r.cut) == cut), "megawatts"))
#let hosting-gains(cut) = places.map(p => size-at(p, cut) / size-at(p, 0.0) - 1)
#let hosting-median(cut) = {
  let sizes = places.map(p => size-at(p, cut)).sorted()
  sizes.at(calc.quo(sizes.len(), 2))
}

#let market = table-of("market-events.csv")
#let market-cost(way, cut) = total(col(market.filter(r => r.market == way and r.cut == cut), "dollars"))
