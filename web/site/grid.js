// The power network outside: what every line carries, and what happens if one of them fails.

export class Grid {
  constructor(engine, table) {
    this.engine = engine;
    this.table = table;
    this.broken = null;
    const { buses, branches, generators } = table;
    const numbers = Float64Array.from([buses, branches, generators].flat(2));
    const at = engine._malloc(numbers.byteLength);
    engine.HEAPF64.set(numbers, at / 8);
    engine._ebb_grid_load(at, buses.length, branches.length, generators.length, table.base_mva, table.reference);
    engine._free(at);
    this.out = engine._malloc(branches.length * 16);
  }

  // Two numbers for each line: the share of its limit that it carries, and its megawatts.
  flow(megawatts) {
    const { bus, megavars_each } = this.table.center;
    const [own, reactive] = this.table.buses[bus];
    this.engine._ebb_grid_demand(bus, own + megawatts, reactive + megavars_each * megawatts);
    this.engine._ebb_grid_flow(this.out);
    const start = this.out / 8;
    return Float32Array.from(this.engine.HEAPF64.subarray(start, start + 2 * this.table.branches.length));
  }

  break(line) {
    this.repair();
    this.engine._ebb_grid_set_in_service(line, false);
    this.broken = line;
  }

  repair() {
    if (this.broken !== null) this.engine._ebb_grid_set_in_service(this.broken, true);
    this.broken = null;
  }

  // The line that carries the most of its limit.
  worst(megawatts) {
    const flow = this.flow(megawatts);
    let line = 0;
    for (let i = 0; i < flow.length; i += 2) if (flow[i] > flow[2 * line]) line = i / 2;
    return { line, load: flow[2 * line] };
  }

  // Lets every line fail once. Returns those after which another one is overloaded, worst first.
  tryAll() {
    const found = [];
    for (const line of this.table.may_fail) {
      this.break(line);
      const worst = this.worst(this.table.center.megawatts);
      if (worst.load > 1) found.push({ broken: line, ...worst });
    }
    this.repair();
    return found.sort((a, b) => b.load - a.load);
  }

  // The most that the data center may take now without an overload.
  room() {
    let least = 0;
    let most = this.table.center.megawatts;
    while (most - least > 0.01) {
      const middle = (least + most) / 2;
      if (this.worst(middle).load > 1) most = middle;
      else least = middle;
    }
    return least;
  }
}
