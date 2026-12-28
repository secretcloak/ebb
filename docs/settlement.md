# How the grid would score it

A receipt proves the level that was reached. Payment needs one more number: how much power was given
up. Nobody can meter power that was not drawn, so every method compares the meter with an estimate.
The choice of estimate decides who gets paid for what. **The events here are simulated.**

Ebb scores each event by two methods for [PJM](https://www.pjm.com), the largest power grid in the
United States:

- **PJM's rule** uses one number for the whole year, the *peak load contribution*: what the customer
  drew when the grid was busiest. An hour's cut is that number less the metered load. A load above it
  counts as zero.
- **The market monitor's proposal** compares the load with a *customer baseline*, and counts increases
  against the customer. The monitor is the independent body that audits PJM's market. It
  [writes](https://www.monitoringanalytics.com/reports/PJM_State_of_the_Market/2026/2026q2-som-pjm-sec6.pdf)
  that the current rule counts load that was low already as a response. It also asks for five-minute
  readings, which Ebb's meter exceeds.

The baseline follows
[PJM's tariff, section 3.3A](https://agreements.pjm.com/eTariff/transformedTariffs/oatt/Sections/4483.html):
the average of the highest four of the five latest weekdays, shifted by the difference over the three
hours that end one hour before the event.

## Results

A simulation also knows the truth, because a twin of the data center served the same requests without
the event. So each method can be marked.

| Method | Average credit | Average error | Range of errors |
| --- | ---: | ---: | ---: |
| PJM's rule | 172.0 kW | 20.9% | -44% to +35% |
| The monitor's | 160.9 kW | 2.3% | -7% to +9% |

74 events of one to four hours. The error is against the twin.

By time of day:

| Eastern time | Events | Really given up | PJM's rule | The monitor's |
| --- | ---: | ---: | ---: | ---: |
| 00:00 to 06:00 | 20 | 207 kW | 250 kW | 207 kW |
| 06:00 to 12:00 | 22 | 144 kW | 153 kW | 147 kW |
| 12:00 to 18:00 | 20 | 118 kW | 91 kW | 118 kW |
| 18:00 to 24:00 | 12 | 180 kW | 213 kW | 181 kW |

PJM's rule is close on average and off by a fifth for the typical event. At night it credits power that the
data center would not have drawn anyway. In the afternoon, when the grid is most likely to need help
and the load is above its yearly number, it misses a quarter of what was really given up. The
monitor's method stays within 10% for every event.

For a data center whose load follows its users, that is an argument for the monitor's method, both for
the grid and for the data center.

## What to be careful about

- **The recording is short.** The tariff wants five earlier weekdays. The recording has five days in
  all, so these baselines rest on two or three.
- **The simulated load is smoother than a real one.** The baseline came within 0.6% of the twin on
  average. A real site has holidays, launches and outages, and will do worse.
- **The peak load contribution is made up.** It is the average load between 5 and 6 pm Eastern on the
  four weekdays in the recording. The real one comes from the five busiest hours of the past summer.
  With any other hour from 1 pm to 7 pm, the average error of PJM's rule is between 21% and 32%.
- **PJM meters by the hour**, so events of half an hour are left out. So are events on the weekend, for
  want of an earlier one. Loss factors are left out too, as they scale both methods alike.
- **This is a reading of public rules, not advice on them.** PJM's manuals decide a real case.

```sh
python experiments/usual_power.py data/replays/azure-2024.ebbr data/twin/usual-power.csv  # minutes
python experiments/settlement.py data/twin/usual-power.csv data/results                   # seconds
```
