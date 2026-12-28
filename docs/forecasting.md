# Forecasting the traffic

A power cut is promised before it is needed, so Ebb has to know how much work will arrive during it.
This page explains the forecaster and measures its errors on real recorded traffic.

## The method

Take the last day of the same kind, working day or weekend. Compare the last half hour with the same
half hour on the last day like today, and scale the forecast by the difference.

That is all. It needs one day of history, has nothing to train, and an operator can check it by hand.
The code is [`forecast.py`](../python/ebb/forecast.py).

## Errors

A forecast is made at every full hour, for the next five hours, and sees only what came before. The
error is the average distance from what really arrived, as a share of the average that arrived.

| Service | Method | 1st hour | 2nd | 3rd | 4th | 5th | All |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Coding | The level now | 15.2% | 30.1% | 44.4% | 59.5% | 75.8% | 45.0% |
| Coding | Yesterday | 21.7% | 21.1% | 21.3% | 22.5% | 25.0% | 22.3% |
| Coding | Yesterday, scaled | 12.4% | 16.1% | 18.6% | 21.7% | 25.3% | 18.8% |
| **Coding** | **Same kind of day, scaled** | **11.5%** | **13.0%** | **13.9%** | **14.9%** | **15.4%** | **13.8%** |
| Coding | Gradient-boosted trees | 13.8% | 17.8% | 21.2% | 25.1% | 29.7% | 21.5% |
| Chat | The level now | 8.1% | 14.0% | 18.0% | 19.5% | 19.5% | 15.8% |
| Chat | Yesterday | 23.6% | 23.4% | 23.0% | 22.8% | 22.6% | 23.1% |
| Chat | Yesterday, scaled | 7.8% | 9.7% | 10.9% | 12.0% | 13.2% | 10.7% |
| **Chat** | **Same kind of day, scaled** | **8.0%** | **9.4%** | **10.5%** | **10.9%** | **12.0%** | **10.2%** |
| Chat | Gradient-boosted trees | 10.0% | 12.3% | 13.7% | 15.0% | 15.9% | 13.4% |

There are 110 forecasts for coding and 139 for chat, and they overlap. Every method is judged on the
same ones. They start once the trees had enough history to learn from.

## What this shows

- **The simple method wins.** The trees get all the simple forecasts, the recent trend and the time of
  day as inputs, and learn again every six hours. With less than a week to learn from, they still do
  worse. The plan was to keep the bigger model only if it beat the simple one, so Ebb does without it.
- **The kind of day matters for coding.** That traffic falls by three quarters at the weekend. Scaling
  yesterday alone is wrong on Saturday and on Monday.
- **A forecast is still off by 10% to 14%.** A promise cannot rest on it directly. The next step uses
  the size of past errors to decide how much is safe to promise.

## Limits

- The recording covers one week, so the method has seen one weekend. The four simple methods were
  compared on the same week that is reported here, which flatters the winner a little.
- With months of history, trees or a larger model may win. The comparison is worth repeating then.
- Holidays, launches and outages are not in the recording. Nothing here predicts them.

Reproduce the table with:

```sh
pip install -e '.[experiments]'
python experiments/forecast_errors.py data/replays/azure-2024.ebbr
```
