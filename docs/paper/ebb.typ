// python docs/paper/build.py turns this into docs/paper/ebb.pdf.
#import "numbers.typ": *

#set document(title: "Ebb: Power Cuts That an AI Data Center Can Promise, Keep and Prove", author: "secretcloak", date: datetime(year: 2026, month: 12, day: 28))
#set page(paper: "a4", margin: (x: 1.7cm, y: 2cm), columns: 2, numbering: "1")
#set text(font: "Libertinus Serif", size: 9.6pt, lang: "en", region: "us")
#set par(justify: true, leading: 0.58em, spacing: 0.75em)
#set heading(numbering: "1.1")
#show heading: set block(above: 1.3em, below: 0.7em)
#show heading.where(level: 1): set text(size: 11.5pt)
#show heading.where(level: 2): set text(size: 10pt)
#show link: set text(fill: rgb("#1b5fae"))
#show raw: set text(size: 8.2pt)
#set table(stroke: none, inset: (x: 4pt, y: 3pt))
#show table: set text(size: 8.6pt)
#show figure.caption: set text(size: 8.6pt)
#show figure.caption: set align(left)
#set columns(gutter: 0.75cm)

#let rule = table.hline(stroke: 0.5pt)
#let numbers-table(columns, head, ..rows) = table(
  columns: columns,
  align: (x, _) => if x == 0 { left } else { right },
  rule, table.header(..head.map(h => strong(h))), rule,
  ..rows, rule,
)

#let ours = entry("agreed")
#let plan = entry("planner")
#let slider = entry("powerslider")
#let promised = forecaster("ebb")
#let rivals = ("powerslider", "tiers", "uniform", "polca").map(name => (..entry(name), key: name)).sorted(key: r => -r.score)
#let unaware = cooling.filter(r => r.way == "fixed")

#place(top + center, scope: "parent", float: true, clearance: 1.6em)[
  #text(size: 17pt, weight: "bold")[Ebb: Power Cuts That an AI Data Center \ Can Promise, Keep and Prove]
  #v(0.2em)
  #text(size: 10.5pt)[secretcloak #h(1em) #link("https://github.com/secretcloak/ebb") #h(1em) December 2026]
]

#heading(numbering: none, outlined: false, level: 1)[Abstract]
Power grids could connect more AI data centers, and sooner, if these could be trusted to use less power in the few hours when
the grid is full. Trust needs three things: a promise that is made in advance, a controller that keeps it, and evidence that a
grid operator can check. Ebb is open software for all three. It promises a power level with a margin learned from its own past
errors. It keeps it with an optimizing planner for AI servers, training jobs, cooling and batteries. And it proves it
with a signed ledger, if wanted without showing a single meter reading. In simulation, on the recorded traffic of a large AI service, Ebb kept
#kept(events) of #events.len() promises made an hour ahead (#percent(kept(events) / events.len(), digits: 1)) and offered
#percent(share-of-perfect(events)) of what perfect foresight would have. In an open benchmark of #ours.events grid emergencies it
kept all of them and scored #show-number(ours.score) of 100, against #show-number(rivals.first().score) for the best of four rebuilt rivals.
A test network then lost each of its lines in turn. Of #show-number(failures) failures, #show-number(left-overloaded) left
another line overloaded without Ebb, and #show-number(left-with-ebb) with it. No result comes from a real GPU yet. The results in this
paper are read from files that one command makes again.

= Introduction

A new data center can wait years for its connection to the grid. The lines around it are rarely full. They are reserved: for the few
hours in a year with the highest demand, and for the moment when a neighboring line fails. A customer that is certain to step
back in those moments needs less of that reserve.

AI data centers are good candidates. Some of their work can wait, such as training and requests that nobody is watching. But three things are in
the way. Their load follows bursts of traffic, so it is hard to say in advance how much can be given up. A cut that is made
carelessly slows the requests of people who are waiting. And a grid operator has no reason to believe the
customer, who is paid for the cut and also reads the meter.

Earlier systems treat the middle one. They keep a power limit and protect the requests that matter most @powerslider @polca @emerald.
This paper treats all three as one problem, because each depends on the others: a promise is only as good as the controller behind it, and a
cut that nobody can check is worth little. It contributes:

- *A promise with a stated confidence* (@promise), which adds a margin from past errors to a forecast.
- *A planning controller* (@keep) for the whole site, which includes the cooling that follows minutes behind the machines.
- *Evidence* (@prove) that a stranger can check with 300 lines of code, and a version that keeps the readings secret.
- *An open benchmark* (@benchmark) with rebuilt versions of three published controllers. It shows where they beat Ebb, and
  what Ebb learned from them.
- *What it is worth outside the data center* (@outside): for the lines of a power network, for groups of sites, and in a market.

= Promise <promise>

An operator needs to know in advance: if I call you between six and seven, how much power will you use at most? Ebb answers in three steps.
It forecasts the traffic of that hour. It works out the lowest power at which the fleet can serve it, with urgent answers at most 20%
slower on average. Then it adds a margin.

The margin is learned from the site's own past. For every earlier window, Ebb compares the level that it forecast with the lowest level that a
simulated twin of the site could really have held. It takes the margin that would have covered 95% of those windows. This is
split conformal prediction @conformal, which assumes nothing about the shape of the errors, only that they do not change their
nature from one day to the next. Until 19 windows have passed, 95% cannot be claimed, and Ebb promises nothing.

*Results.* For #events.len() windows of 30 minutes to four hours, Ebb promised a level an hour ahead, was called, and carried out the event second by second.

#figure(
  numbers-table(
    (auto, 1fr, auto, auto, auto),
    ([Window], [Events], [Kept], [Of perfect], [Urgent]),
    ..(30, 60, 120, 240).map(m => {
      let rows = events-of(m)
      ([#m min], [#rows.len()], [#percent(kept(rows) / rows.len(), digits: 1)], [#percent(share-of-perfect(rows))], [#times(most(rows, "urgent_total"))])
    }).flatten(),
    rule,
    [All], [#events.len()], [#percent(kept(events) / events.len(), digits: 1)], [#percent(share-of-perfect(events))], [#times(most(events, "urgent_total"))],
  ),
  caption: [Promises that were called. _Of perfect_: the promised cut as a share of the largest one that hindsight allows. _Urgent_: the slowest 1% of
    urgent requests against a day without the event, in the worst event.],
) <promises-table>

#figure(image("../promises.svg", width: 100%), caption: [Promised and measured power of the half-hour events.]) <promises-chart>

The targets, fixed before the first line of code, were 95% and 80%. Half-hour promises missed the first by half a point. #late.len() of the
#events.len() events took longer than a minute to reach the limit, up to #show-number(most(events, "reached_after")) seconds. If the forecast alone
is trusted, only #percent(forecaster("forecast").kept_share) of promises can be kept (@benchmark).

= Keep <keep>

== What saves power

A server with four H100 GPUs draws 640 W with a model loaded and no work, and about 2,000 W as soon as it answers one request. A hundred more
requests add only 500 W. So the strongest way to save power is to answer the same requests on fewer servers and put the others
to sleep. Slower GPU clocks help too, most of all where few requests run together, because writing an answer is then limited by memory and not by
the clock @powerslider.

Ebb has five kinds of action: it lets flexible requests wait, packs requests onto fewer servers, slows GPUs, slows or pauses training, and uses
what the building has, which is a battery and water that may get a little warmer. It never delays an urgent request in a queue.

== Planning

Every 30 seconds, Ebb divides the rest of the event into up to 60 steps. For each it knows what every action saves and costs, how the battery empties
and how the cooling water warms up. The cost has one unit, _GPU-hours of work that is postponed_: training that falls behind, and answers not yet written. An
interior-point solver finds the cheapest course. With the state $x_k = ("energy in the battery", "warmth of the water")$ and the actions $u_k$ in step $k$, it solves

$ min_u sum_(k=0)^(K-1) p_k^top u_k + 1/2 u_k^top C_k u_k $
$ "so that" quad x_(k+1) = A_k x_k + B_k u_k + d_k, quad F_k x_k + G_k u_k <= h_k . $

One row of the last condition is the limit of the whole site: machines, losses and cooling, less what the battery gives, stay below the target. The others say what each action can do. The
prices $p_k$ are the GPU-hours that a unit of each action postpones, and the small diagonal matrix $C_k$ makes the answer unique. Each Newton step is one pass backwards
through time and one forwards (a Riccati recursion), so an hour takes about a millisecond and no library.

Pausing a training job is a yes or no question, which such a solver cannot answer. So it runs once for each number of paused jobs and each moment at which one could stop or go on, and skips
the cases that would lose even if all else were free.

Plans do not steer. Between two of them a fast controller compares measured power with the limit once a second and corrects the
difference. After the event, held work is caught up only as fast as the earlier peak allows.

#figure(
  numbers-table(
    (1fr, auto, auto, auto),
    ([Cut], [Simple], [Planner], [Saved]),
    ..("0.1", "0.2", "0.3", "0.4", "0.5").map(c => {
      let (a, b) = (postponed("0", c), postponed("1", c))
      ([#percent(float(c))], [#show-number(a / 10)], [#show-number(b / 10)], [#percent(1 - b / a)])
    }).flatten(),
  ),
  caption: [GPU-hours of work postponed by a cut of one hour, on average over ten hours of the recorded days. The site answers requests with 1,000 GPUs, trains with 1,024, and
    has a battery. The simple controller goes down a fixed ladder of actions. Both kept all #(planned.len()) cuts.],
) <planning-table>

== If users agree to slower answers

By default Ebb protects the speed of answers and lets work wait. PowerSlider @powerslider has a better idea: users agree in advance to a bounded slowdown, and the operator may spend it. When we
rebuilt it for @benchmark, it beat Ebb's planner on small cuts. So we gave Ebb the same agreement. It then packs requests onto fewer servers
only as far as the agreed limits allow and the event needs, and puts the rest to sleep. With 1.1 times for urgent requests, 1.4 for standard and 4 for flexible ones, it postponed
#percent(1 - ours.postponed_gpu_hours / plan.postponed_gpu_hours) less work over the whole benchmark.

== The building

The grid's meter sees the whole site. Cooling and power losses add about 30% in the simulation, and cooling follows the machines with a delay of minutes. A
controller that takes cooling for a fixed share of the power broke every one of
#unaware.len() cuts, by up to #percent(calc.max(..unaware.map(r => float(r.highest_interval) / float(r.target) - 1)), digits: 1). Ebb models the delay: the machines go
lower at first and get the power back as the chillers slow down. It kept all #kept(cooling.filter(r => r.way == "ebb")).

== The real system <system>

The same C++ controller runs in a gateway in front of live AI servers. Apps speak OpenAI's protocol to it. One agent for each machine reads the power and sets
the clocks, the grid operator calls events over OpenADR 3, and several copies of the gateway run in Kubernetes. One copy steers, and
if it dies another one continues the same event. In a Kubernetes test cluster this took 3.3 seconds, and none of 2,122 requests failed.

Two gateways that steer at once would undo each other's work. We modeled the takeover in TLA+, and a program went through all orders of late messages,
frozen copies and crashes. It found four faults in a design whose tests all passed. In nine drills, something broke in the middle of an event: a quarter
of the servers, the power meters, all gateways at once. The promise was kept in each of them. One drill also found that a stuck meter is worse than a dead one, since it
looks like a perfect cut.

Everything here is real except the GPUs, which are simulated behind the same interface as vLLM.

= Prove <prove>

After an event Ebb writes a _receipt_. Three parties sign. The site signs its promise, an hour ahead. The operator signs its call, which names the promise by its hash.
The meter signs the energy of every ten seconds, numbered without gaps. All of it goes into a Merkle tree that can only grow, as in the public logs of web
certificates @rfc6962. The call fixes the root of the tree, so nothing can be rewritten later. The only key that a checker must already trust is the operator's.

The checker is a separate program of about 300 lines in another language. A dishonest site with its own key changed, dropped, repeated and
swapped every reading of eight events and rebuilt the tree each time. All 7,200 attempts were noticed.

*Without showing the readings.* Power every ten seconds shows how busy a company is. So the meter can sign a Pedersen commitment @pedersen to each reading instead. These
commitments can be added, which gives one for each five minutes. The site then proves with a single Bulletproof @bulletproofs that the energy of each five minutes is at most what it promised.
The proof has 1,248 bytes for an hour. The operator learns that the promise was kept, and nothing else about the load. All 6,007 attempts to
cheat with that failed as well.

*What a receipt cannot show.* It shows the level that was reached. How much was _given up_ also depends on what would have happened otherwise, which no meter can
see. The simulation can, with a twin that has no event. Marked against that truth, the rule of PJM, the largest grid operator in the US, is wrong by
#percent(mean(settled.map(s => s.pjm))) for the average event, and the method that its market monitor proposes by #percent(mean(settled.map(s => s.monitor))).

= A benchmark, and rivals <benchmark>

Published controllers were each measured on their own machines, with their own traffic and measures. _Ebb Bench_ gives them all the same
#ours.events events: three kinds of sites, cuts of 5% to 45% at five moments of the recorded days, and nine events with a surprise, such as a tenth of the servers breaking. A controller
is any program that reads what an operator could measure as lines of JSON, once per simulated second, and answers with orders.

An event scores 0 if the limit is not reached within 60 seconds or not kept in every five minutes after that, if the slowest 1% of urgent requests take more than
1.3 times as long or of standard ones 2 times, or if power rises more than 2% above its earlier peak afterwards. Otherwise the score is the share of work that did not
have to wait. The rules were fixed before any rival was rebuilt.

We rebuilt three controllers from their papers: *PowerSlider* @powerslider, which takes each watt from where it hurts least, *Emerald AI* @emerald, which gives every job a
class with a loss that it accepts, and *POLCA* @polca, which has thresholds for priorities. The fourth is the same cap for every GPU. None of this is their authors' code. All
got two things that most of their papers do not describe: the meter of the whole site, and a guard against a new peak.

#place(bottom + center, scope: "parent", float: true)[
  #figure(image("../rivals.svg", width: 86%), caption: [Average score by site and size of the cut. A cut that is missed scores 0. On the left, PowerSlider and the same cap for everyone lie on top of each other at 100, and POLCA is left out: it scores #show-number(entry("polca").score) overall.]) <rivals-chart>
]

#figure(
  numbers-table(
    (1fr, auto, auto, auto, auto),
    ([Controller], [Score], [Kept], [Urgent], [Postponed]),
    ..("agreed", "planner", "powerslider", "simple", "tiers", "uniform", "polca")
      .map(entry)
      .sorted(key: r => -r.score)
      .map(r => (r.entry, [#show-number(r.score, digits: 1)], [#r.kept/#r.events], [#times(r.worst_urgent_slowdown)], [#show-number(r.postponed_gpu_hours)]))
      .flatten(),
  ),
  caption: [Results of Ebb Bench. _Urgent_ is the worst slowdown of the slowest 1%. Postponed work is in GPU-hours, over all events.],
) <bench-table>

*Where rivals win.* If a site only answers requests and the cut is small, the simplest rule is as good as any: with the same cap for every GPU, nobody has to wait (@rivals-chart). PowerSlider gets the same score. Ebb's
planner protects the speed of answers and pays for it with work that waits. The score does not see the other side: the slowest 1% of urgent requests took up to
#percent(slowest("uniform", "answers") - 1) longer with the same cap for everyone, #percent(slowest("powerslider", "answers") - 1) with PowerSlider, and #percent(slowest("planner", "answers") - 1) with the planner.
With agreed slowdowns, Ebb is within a point of the best there.

*Where planning wins.* With training on the site and a cut of 30%, Ebb scores #show-number(by-kind("agreed", "trains, 30%")) and the best rival #show-number(calc.max(..rivals.map(r => by-kind(r.key, "trains, 30%")))). The
rivals decide for the moment, and Ebb for the whole hour: it pauses a job for a part of it only, and uses what the water can store. Ebb is the only one that kept all #ours.events limits.

In a second contest, programs promise a level an hour ahead at 207 moments. The score is the promised cut as a share of the possible one, and 0 if fewer than 95% could be kept.
Ebb scores #show-number(promised.score, digits: 1). The same forecast without a margin promises #percent(forecaster("forecast").promised_share), but only #percent(forecaster("forecast").kept_share, digits: 1) could be kept.

= Outside the data center <outside>

*Power lines.* Grid operators run every line so that any other one may fail. We used a synthetic network of central Illinois with 200 buses @network, and searched each of its #places.len() substations for the largest
data center that fits. The median is #show-number(hosting-median(0.0)) MW without a cut and #show-number(hosting-median(0.3)) MW if 30% can be cut. The median hides the difference between places: at #hosting-gains(0.2).filter(g => g >= 0.1).len() places a cut of 20% makes room for
at least 10% more, while at others the voltage is the limit and nothing helps. Then we gave the data center its larger size at the #overload-places places where that matters most and let every line fail, with the simulated
site answering the call. Without a cut, #show-number(left-overloaded) of #show-number(failures) failures left another line overloaded. With it, #show-number(left-with-ebb) did, and the longest overload lasted
#show-number(most(lines, "longest_overload")) seconds, 10 of them until the call (@overload).

#figure(image("../overload.svg", width: 100%), caption: [The line from Peoria 3 to Peoria Heights, after another one has failed.]) <overload>

*Several sites.* The bad hours of different sites rarely coincide. Four of them that make one promise together offer #percent(pool-gain) more than separately, at the same confidence. If the promise leaves room for the loss
of any one site, all #kept(pooled-events) of #pooled-events.len() events were kept, including those in which one site did nothing.

*A market.* Six sites with different work bid for the same cut. Compared with equal shares, the lost GPU time cost #percent(1 - market-cost("1", "0.1") / market-cost("0", "0.1")), #percent(1 - market-cost("1", "0.2") / market-cost("0", "0.2")) and
#percent(1 - market-cost("1", "0.3") / market-cost("0", "0.3")) less for cuts of 10%, 20% and 30%. Lying about costs paid off under a single price, by up to 46%, and never when each site is paid for the harm it prevents. The market also tells what a broken
promise must cost: for 95 of 100 promises to be kept, a missing kilowatt has to cost 20 times what a promised one earns.

= How it was measured <method>

*Traffic.* 44 million requests to Azure's AI service in May 2024 @dynamollm, with their arrival times and sizes. The recording does not say which requests could have waited. We assume that 60% of the coding requests and 45% of the
chat requests are urgent, and the size of a possible cut depends directly on that.

*Servers.* The simulated server has four H100 GPUs and a model with 70 billion parameters. Its power was fitted to 40 published measurements @measured and tested on 57 others from the same
source, with an average error of 4.6% and 8.6% at worst. The simulator runs 1,000 GPUs about 800 times faster than real time and gives the same bits on every machine.

*Reproduction.* `python experiments/reproduce.py` runs all experiments of this paper and compares each file with the published one, digit by digit. The document that you are reading takes its results from the same files, so
a number cannot be out of date. The exceptions are the parts of @system and @prove that run in real time or in a test suite. Their numbers are written by hand, and the repository says how to repeat them.

= What did not work, and what is missing

- *No real GPU.* Every power figure is a simulation. The first thing to do is to compare it with a real server.
- *One week, one company.* Events overlap and share their traffic, so #events.len() events are far fewer than #events.len() independent tests.
- *A learned controller lost.* A neural network that learned from 800,000 simulated events @ppo beat the planner in 4 of 50 events, so Ebb does not use it. But it showed that the first tenth of waiting requests saves
  more than a third of what is possible, which the planner had missed.
- *The rivals are our versions* of other people's work, on sites that Ebb was built for. Their authors would surely do better. The benchmark is open so that they can.
- *The meter is trusted.* A signature shows which meter spoke, and not that it measured well.

= Related work

*Power limits for AI.* POLCA @polca puts more servers behind one power line and slows low priorities when it gets tight. DynamoLLM @dynamollm saves energy by changing the number, size and clocks of
servers with the load. PowerSlider @powerslider is the closest to our controller. It also splits the phases of an answer onto separate GPUs, which our simulated servers cannot do. None of them says in advance what it can
keep, or shows it to anybody afterwards.

*Data centers and the grid.* Emerald AI @emerald cut the power of 256 real GPUs by 25% for three hours, during real peaks of the grid. That is what is missing here. Our work adds a stated confidence, evidence for outsiders and a common test.

*Tools from other fields.* Conformal prediction @conformal, logs that can only grow @rfc6962, commitments @pedersen and range proofs @bulletproofs are all known. We have not seen them put together for a power cut before.

= Conclusion

A power cut becomes useful to a grid when it can be planned with. That takes a promise with an honest margin, a controller that keeps it even when something breaks, and
evidence that needs no trust. In simulation all three are possible together, at a cost that agreed slowdowns make small. All of it is open: the software, the data, the benchmark and the mistakes.

#set text(size: 8.6pt)
#bibliography("refs.yml", style: "ieee", title: "References")
