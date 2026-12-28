// A search inside the battle script itself (what a client's local battle could run: no replay, no engine outside the
// script). Appended to the script (smart_ai.inject_search); ES5 for the client's Duktape 2.1 (no Map, WeakMap,
// Symbol). Its gate: mode "noop" (a search that tries and then lets the AI choose) plays the stock battle exactly,
// in V8 and in the original engine.
//
// When a turn may begin (the native side's Battle_TryBeginNextTurn with its second argument set), the wrapper:
//   1. snapshots the battle in place: every object reachable from the battle (P), its own properties and prototype
//      (a visited object gets a non-enumerable mark: the engine's Duktape has no Map);
//   2. probes: runs the turn with the externs stubbed; the AI's decision for a unit of the searched team throws, so
//      the wrapper learns the unit's options; restores;
//   3. tries each candidate option: runs the turn with that option forced and `horizon` more turns, with the
//      externs stubbed; scores the health margin; restores; `rollouts` times each;
//   4. puts the externs back and runs the turn for real with the best option.
// The battle's random numbers (Math.random, the sort's pivots) are buffered: what the turn draws before the decision
// (a turn's start draws too: who acts, effects) is drawn again from the buffer by the probe, every try and the real
// turn, so each sees the decision the real turn makes, and the battle draws the stream it would without a search.
// From the decision on, a try draws private numbers (its seed), so the real stream is not used up.
// A decision inside a try (another unit, a later turn) is the AI's own.
//
// Mode "search": the decisions searched are those of the units whose AI is ImitAi (smart_ai; the script's _ImitAi:
// its _opts / _feats list and describe a unit's options, its wv takes the target in _bu / _ba / _bt); the candidates
// are the `topk` options its model scores best (the class's `score`, smart_ai.imit_scores_js), and forcing one sets the
// ability and its target as ImitAi's own pick does. Mode "noop": the decisions of team CONF.team's units, 3 unforced
// tries, then the AI chooses (the gate: the battle must be the stock one).
//
// Placeholders filled by insearch.inject_search (which drops these comments): __TRY__ (the turn entry's global),
// __EXTERNS__ (extern globals), __SPAWN__ / __ENDED_TEAM__ / __ENDED__ (externs whose stubs answer or record),
// __CONF__ (JSON: mode, team, topk, horizon, rollouts, seed; seed 0: the battle's own, __battleSeed, set by
// seeding.seeded_js).
;(function () {
  var G = Function("return this")();
  var CONF = __CONF__;
  var TRY = "__TRY__", EXTERNS = __EXTERNS__;
  var orig = G[TRY];
  var MARK = "\u0001snap";
  var gen = 0;
  var PROBE = { probe: true };
  var IMIT = null, SCORE = null;
  if (CONF.mode === "search") {
    if (typeof _ImitAi !== "function" || typeof _ImitAi.score !== "function") throw new Error("search: no ImitAi scoring its options");
    IMIT = _ImitAi; SCORE = _ImitAi.score;
  }
  var S = G.__SEARCH = { mode: null, unit: null, options: null, forced: null, trySeed: null, real: false, decisions: 0, searched: 0,
                         missed: 0 };

  function skip(o) {
    return o === G || o === Object.prototype || o === Function.prototype || o === Array.prototype || o === Math ||
           o === JSON || o === String.prototype || o === Number.prototype || o === Boolean.prototype;
  }

  // every object reachable from roots: [object, prototype, names, descriptors]
  function snapshot(roots) {
    var recs = [], stack = roots.slice(), g = ++gen;
    while (stack.length) {
      var o = stack.pop();
      if (o === null || (typeof o !== "object" && typeof o !== "function") || skip(o)) continue;
      var m = Object.getOwnPropertyDescriptor(o, MARK);
      if (m) { if (m.value === g) continue; o[MARK] = g; }
      else if (Object.isExtensible(o)) Object.defineProperty(o, MARK, { value: g, writable: true, enumerable: false, configurable: true });
      else continue;  // a frozen object cannot change: nothing to restore
      var names = Object.getOwnPropertyNames(o), descs = [];
      for (var i = 0; i < names.length; i++) {
        if (names[i] === MARK) { names.splice(i, 1); i--; continue; }
        var d = Object.getOwnPropertyDescriptor(o, names[i]);
        descs.push(d);
        if ("value" in d) stack.push(d.value);
      }
      var proto = Object.getPrototypeOf(o);
      stack.push(proto);
      recs.push([o, proto, names, descs]);
    }
    return recs;
  }

  function restore(recs) {
    for (var r = 0; r < recs.length; r++) {
      var o = recs[r][0], names = recs[r][2], descs = recs[r][3];
      if (Object.getPrototypeOf(o) !== recs[r][1]) Object.setPrototypeOf(o, recs[r][1]);
      var want = {};
      for (var i = 0; i < names.length; i++) want[names[i]] = true;
      var now = Object.getOwnPropertyNames(o);
      for (i = 0; i < now.length; i++) {
        if (now[i] !== MARK && !want[now[i]] && !(Array.isArray(o) && now[i] === "length")) delete o[now[i]];
      }
      if (Array.isArray(o)) {
        for (i = 0; i < names.length; i++) if (names[i] === "length") { if (o.length !== descs[i].value) o.length = descs[i].value; break; }
      }
      for (i = 0; i < names.length; i++) {
        var d = descs[i], cur = Object.getOwnPropertyDescriptor(o, names[i]);
        if (!cur) { Object.defineProperty(o, names[i], d); continue; }
        if ("value" in d) {
          if (cur.value !== d.value && !(cur.value !== cur.value && d.value !== d.value)) {
            if (cur.writable) o[names[i]] = d.value; else if (cur.configurable) Object.defineProperty(o, names[i], d);
          }
        } else if (cur.get !== d.get || cur.set !== d.set) Object.defineProperty(o, names[i], d);
      }
    }
  }

  // mulberry32 on a seed: a try's own random numbers (the battle's are left where they were). Duktape 2.1 has no
  // Math.imul (seeding.py's _MULBERRY has the same one)
  function imul(a, b) { var h = (a >>> 16) & 0xffff, l = a & 0xffff; return (l * b + (((h * b) & 0xffff) << 16)) | 0; }
  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      var t = a;
      t = imul(t ^ (t >>> 15), t | 1);
      t ^= t + imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // a random stream replayed from its start: what is drawn is kept until trim(), rewind() draws it again
  function buffered(src) {
    var b = { a: [], i: 0 };
    b.f = function () { if (b.i === b.a.length) b.a.push(src()); return b.a[b.i++]; };
    return b;
  }
  var streams = [buffered(Math.random)];
  Math.random = streams[0].f;
  if (typeof G.__dukSortRandom === "function") { streams.push(buffered(G.__dukSortRandom)); G.__dukSortRandom = streams[1].f; }
  function rewind() {
    for (var i = 0; i < streams.length; i++) streams[i].i = 0;
    Math.random = streams[0].f;
    if (streams[1]) G.__dukSortRandom = streams[1].f;
  }
  function trim() { for (var i = 0; i < streams.length; i++) { streams[i].a = streams[i].a.slice(streams[i].i); streams[i].i = 0; } }

  var saved = null, tryState = null;
  function enterTries() {  // the externs stubbed (the native side sees nothing)
    saved = { externs: {} };
    for (var i = 0; i < EXTERNS.length; i++) saved.externs[EXTERNS[i]] = G[EXTERNS[i]];
    for (i = 0; i < EXTERNS.length; i++) G[EXTERNS[i]] = function () { return undefined; };
    G["__SPAWN__"] = function () { return true; };
    G["__ENDED_TEAM__"] = function (team) { if (tryState && tryState.winner === null) tryState.winner = team; };
    G["__ENDED__"] = function (e) { if (tryState) { tryState.ended = true; if (e && typeof e.ci === "number") tryState.winner = e.ci; } };
  }
  function leaveTries() {
    for (var g in saved.externs) G[g] = saved.externs[g];
    saved = null;
  }
  function seedTry(seed) { Math.random = rng(seed); G.__dukSortRandom = rng((seed ^ 0x5bd1e995) >>> 0); }

  // each team's health: team_hp.js (injected before this file), the one definition of a team's health;
  // at the end, the one before the end's sweep (installed on the battle object once, now)
  __teamHpInstall(P);
  var warned = false;
  function margin(team) {  // the searched unit's team's health minus the other's (a battle's end: half a point more for the winner)
    var h = __teamHp(P), m = team === 1 ? h[1] - h[0] : h[0] - h[1];
    if (tryState.ended) m += 0.5 * (tryState.winner === team ? 1 : -1);
    return m;
  }

  // the unit's options as its ImitAi lists them ([ability, target]; its pool: _ImitAi's or _ImitAiPve's)
  function opts(ai, unit) {
    return ai._opts(unit, ai._pool(unit), false);
  }
  function tid(x) { return x && x.Bn ? x.Bn() : 0; }

  // the unit's `topk` best options by the model, as keys {a: ability id, t: target unit id}: a restore puts the
  // battle's objects back, but a turn makes some anew (a target object of the probe's turn is not the real turn's)
  function candidates(ai, unit) {
    if (CONF.mode === "noop") return [null, null, null];
    var o = opts(ai, unit);
    if (o.length < 2) return [];  // nothing to choose: no search
    var s = SCORE(ai._feats(unit, o, false)), idx = [];
    for (var i = 0; i < o.length; i++) idx.push(i);
    idx.sort(function (x, y) { return s[y] - s[x] || x - y; });
    var out = [];
    for (i = 0; i < idx.length && out.length < CONF.topk; i++) out.push({ a: o[idx[i]][0].fn, t: tid(o[idx[i]][1]) });
    return out;
  }

  // the forced option played as ImitAi plays its own pick (the ability now, its target when the script asks wv),
  // found by its key among the options the unit has now; none such (S.missed): the AI decides
  function force(ai, unit, key) {
    if (key !== null) {
      var o = opts(ai, unit);
      for (var i = 0; i < o.length; i++) {
        if (o[i][0].fn === key.a && tid(o[i][1]) === key.t) { ai._bu = unit; ai._ba = o[i][0]; ai._bt = o[i][1]; return o[i][0]; }
      }
      S.missed++;
    }
    return ai.Yv(unit);
  }

  // the decision of a unit (the script's turn code calls this instead of its AI's Yv)
  G.__sDecide = function (ai, unit) {
    S.decisions++;
    var mine = IMIT ? ai instanceof IMIT : unit.lt && unit.lt() === CONF.team;
    // a decision of a searched unit no probe saw (another entry began the turn): the search missed it
    if (mine && S.mode === null && !S.real) G.Extern_DebugPrint("UNSEARCHED " + unit.Bn());
    if (S.mode === "probe" && mine) {
      S.unit = unit; S.options = candidates(ai, unit); throw PROBE;
    }
    if (S.mode === "force" && unit === S.unit) {
      S.mode = "play";
      // a try: private numbers from its decision on (the battle's own are the real turn's dice, which a try must not
      // know); with CONF.peek (the high AI level) from the end of its turn: the forced turn
      // draws what the real one will
      if (S.trySeed !== null && !CONF.peek) seedTry(S.trySeed);
      return force(ai, unit, S.forced);
    }
    return ai.Yv(unit);
  };

  var announced = false;
  G[TRY] = function (a, b, c) {
    var self = this, args = arguments;
    // once per battle: the search is in the script (a battle whose searched units never decide has no SEARCH line)
    if (!announced) {
      announced = true;
      G.Extern_DebugPrint("INSEARCH " + CONF.mode);
      // the battle's end: the winner the script gives, for the host to check against its own (a try stubs this)
      var ended = G["__ENDED__"];
      G["__ENDED__"] = function (e) { G.Extern_DebugPrint("ENDWIN " + (e && e.ci)); return ended.apply(this, arguments); };
    }
    // a unit has the turn already (a human choosing: this is called on every update): no turn begins, so no AI decides
    if (!b || S.mode !== null || __B.actingUnit(P)) return orig.apply(self, args);
    var t0 = Date.now();
    trim();
    var recs = snapshot([P]);
    enterTries();
    var found = false;
    S.mode = "probe";
    try { orig.apply(self, args); } catch (e) { if (e !== PROBE) { S.mode = null; restore(recs); rewind(); leaveTries(); throw e; } found = true; }
    restore(recs);
    rewind();
    // the team health must be one to trust (team_hp.js teamHpCheck), else this decision is the AI's own
    var why = found ? __teamHpCheck(P) : null;
    if (why && !warned) { warned = true; G.Extern_DebugPrint("SQUADS " + why); }
    var best = null, unit = S.unit, options = found && !why ? S.options : [];
    if (options.length) {
      S.searched++;
      var bestV = -1e18;
      for (var k = 0; k < options.length; k++) {
        var v = 0;
        for (var r = 0; r < CONF.rollouts; r++) {
          tryState = { ended: false, winner: null };
          S.mode = "force"; S.unit = unit; S.forced = options[k];
          S.trySeed = ((CONF.seed || G.__battleSeed || 1) * 7919 + S.searched * 104729 + r * 15485863 + k * 31 + 1) >>> 0;
          orig.apply(self, args);
          if (CONF.peek) seedTry(S.trySeed);
          S.mode = "play"; S.trySeed = null;
          for (var t = 0; t < CONF.horizon && !tryState.ended; t++) orig.call(self, 0, true, false);
          v += margin(unit.lt());
          restore(recs);
          rewind();
        }
        if (v > bestV) { bestV = v; best = options[k]; }
      }
      tryState = null;
    }
    leaveTries();
    // every decision of a searched unit, searched or not (fewer than two options)
    if (found) G.Extern_DebugPrint("SEARCH " + S.searched + " " + (Date.now() - t0) + " " + recs.length + " " + S.missed + " " + options.length);
    if (options.length && CONF.mode !== "noop") { S.mode = "force"; S.unit = unit; S.forced = best; }
    else S.mode = null;
    S.real = found;
    try { return orig.apply(self, args); } finally { S.mode = null; S.forced = null; S.real = false; }
  };
})();
