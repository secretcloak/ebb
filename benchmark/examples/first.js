// A small controller for the benchmark, as a start for your own. It needs Node and nothing else:
//
//     ebb bench cuts --quick -- node benchmark/examples/first.js
//
// Training jobs slow down until the site is just below the limit, and stop one after the other if
// that is not enough. Requests are never touched, so a site without training breaks its promise.
import { createInterface } from "node:readline";

let site;
let cap; // The most that a training GPU may draw, in watts.
let stopped = 0; // Training jobs, the last one first.
let patience = 0; // Seconds until the job that was stopped last has saved its work.

function answer(seen) {
  if (site.training.length === 0) return {};
  const { full_cap: most, lowest_cap: least, gpus } = site.training[0].hardware;
  if (!seen.event) {
    if (cap === most && stopped === 0) return {};
    [cap, stopped] = [most, 0];
  } else {
    // How much every GPU that trains has to give up, or may take back.
    const training = site.training.length - stopped;
    const above = seen.watts - 0.98 * seen.event.watts;
    const change = above / (Math.max(1, training) * site.training[0].servers * gpus);
    patience -= 1;
    if (cap === least && above > 0 && training > 0) {
      if (patience > 0) return {};
      stopped += 1;
      patience = 40;
    } else {
      cap = Math.min(most, Math.max(least, cap - (change > 0 ? change : change / 20)));
    }
  }
  return {
    training: site.training.map((_, i) => ({ cap, pause: i >= site.training.length - stopped })),
  };
}

for await (const line of createInterface({ input: process.stdin })) {
  const message = JSON.parse(line);
  if (message.ebb_bench) {
    site = message; // The first message says what the site is.
    cap = site.training[0]?.hardware.full_cap;
    console.log("{}");
  } else {
    console.log(JSON.stringify(answer(message)));
  }
}
