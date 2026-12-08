// The game's own battle script run in V8 instead of the original engine. The native side is replaced by recording
// callbacks; a battle is set up by replaying the calls the original engine made with each side's
// AI swapped in, then turns are taken one after another (the native side only waited for animations between them).
// One context serves every battle (the script is re-run in it for each battle, which resets its state and keeps
// V8's compiled code warm).
//
// The same code runs in two hosts:
//   Node (makeEngine): the script in a vm context.
//   an embedded V8 without Node (makeEngineGlobal; mini-racer: the battle server's lookahead): on the global object.
"use strict";

var MAX_TURNS = 300;  // a battle lasts 20-50 turns (the script caps it near 90): a stuck one ends as a draw
// team_hp.js: required in Node; loaded before this file in mini-racer (lookahead.py), where it is global
var TEAM_HP = typeof module !== "undefined" && typeof require === "function" ? require("./team_hp.js")
  : { teamHp: __teamHp, teamHpInstall: __teamHpInstall, teamHpCheck: __teamHpCheck };

// mulberry32: the script's Math.random, seeded per battle
function rng(seed) {
  var a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) >>> 0;
    var t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// the LCG a seeded script puts into the original engine (Math.random replaced by it): with job.lcg the battle is the
// one the original engine plays for that seed, so a battle found here can be replayed there
function lcg(seed) {
  var s = seed & 0x7fffffff;
  return function () { s = (s * 1103515245 + 12345) & 2147483647; return s / 2147483648; };  // in doubles, as the script text has it
}

// makeEngineCore(setups, env) -> {runBattle(job, host, ctl), reseed(seed, lcg), turn()}
//   setups: {bindings, battles} (the calls the original engine made, by setup key)
//   env: {ctx: the object the script's globals live on, runScript(): run the battle script in it (resets its state),
//         runTurn(): one Battle_TryBeginNextTurn(0, true, false), setRandom(fn): the script's Math.random,
//         battle(): the script's battle object P (the one run's: a run makes a new one)};
//        duk_sort.js must already be loaded in ctx
//   a result's hp0 / hp1: each team's health by team_hp.js (the one definition a try is scored by)
//   job: {key: "<setup key>", ai: [id0, id1], seed: n, lcg: bool}
//   host: what the host AI (smart_ai.HOST_AI_ID) asks at each decision: host(kind, n, team) -> option index,
//         or -1 for stock En's own choice (kind 0: a unit's ability, 1: a player spell, whose option n-1 is none)
//   ctl (optional): {stopAt: n} ends the battle after turn n (a lookahead's horizon; the host may move it while the
//         battle runs, reading turn()); a battle stopped so has no winner and ended false
function makeEngineCore(setups, env) {
  var bindings = setups.bindings;
  var E = bindings.entries;
  var ctx = env.ctx;
  var st = null;  // the battle in progress (the callbacks write into it)
  var byNative = {};
  Object.keys(bindings.externs).forEach(function (g) { byNative[bindings.externs[g]] = g; });
  ctx.__host = function () { return -1; };
  Object.keys(bindings.externs).forEach(function (g) { ctx[g] = function () { return undefined; }; });
  ctx.Extern_DebugPrint = function () {};
  // the units' callbacks, as the native side gets them (events(): a check of team_hp.js from outside the script,
  // tests/test_lookahead_defender.py)
  ctx[byNative.Extern_SpawnUnit_V2] = function (u) {
    if (u && typeof u.l === "number") st.events.push(["spawn", u.l, u.ez, u.aa]);
    return true;
  };
  ctx[byNative.Extern_HealthChange_V2] = function (h) { if (h && typeof h.l === "number") st.events.push(["health", h.l, h.ar]); };
  ctx[byNative.Extern_Death] = function (unit) { st.deaths++; st.events.push(["death", unit]); };
  ctx[byNative.Extern_Flee] = function (unit) { st.events.push(["flee", unit]); };
  // every unit's turn: the team health a try is scored by must be one to trust (team_hp.js teamHpCheck; a later
  // wave's spawns are checked when they come)
  ctx[byNative.Extern_UnitTurnStart] = function () {
    var why = TEAM_HP.teamHpCheck(env.battle());
    if (why) throw new Error(why);
  };
  ctx[byNative.Extern_SetBattleEndedTeam] = function (team) { if (st.winner === null) st.winner = team; };
  ctx[byNative.Extern_BattleEnded_V2] = function (e) { st.ended = true; if (e && typeof e.ci === "number") st.winner = e.ci; };

  // the script's random numbers and the sort's pivots (duk_sort.js), seeded apart
  function reseed(seed, useLcg) {
    var gen = useLcg ? lcg : rng;
    env.setRandom(gen(seed || 1));
    ctx.__dukSortRandom = gen(((seed || 1) ^ 0x5bd1e995) >>> 0);
  }

  // the steps of a battle, for a caller that replays a recorded battle (battle_server/lookahead.py):
  // begin -> calls (the native side's entry calls) -> turns -> result
  function begin(seed, useLcg, host) {
    st = { winner: null, events: [], deaths: 0, turns: 0, ended: false };
    reseed(seed, useLcg);
    ctx.__host = host || function () { return -1; };
    env.runScript();
    TEAM_HP.teamHpInstall(env.battle());
  }

  function call(g, a) { return ctx[g].apply(null, a); }

  function turns(ctl) {
    while (!st.ended && st.turns < MAX_TURNS && !(ctl && st.turns >= ctl.stopAt)) {
      env.runTurn();
      st.turns++;
      if (ctl && ctl.afterTurn) ctl.afterTurn();
    }
  }

  function result(job) {
    var hp = TEAM_HP.teamHp(env.battle());
    return { key: job && job.key, i: job && job.i, winner: st.ended ? st.winner : null, ended: st.ended, turns: st.turns,
             deaths: st.deaths, hp0: hp[0], hp1: hp[1] };
  }

  function runBattle(job, host, ctl) {
    var calls = setups.battles[job.key];
    if (!calls) return { key: job.key, error: "no setup" };
    begin(job.seed, job.lcg, host);
    var p = 0;
    for (var c = 0; c < calls.length; c++) {
      var g = calls[c][0], a = calls[c][1];
      if (g === E.Battle_RegisterPlayer && job.ai) {
        a = a.slice();
        var id = job.ai[p++];
        if (id !== undefined && id !== null) a[2] = id;
      }
      call(g, a);
    }
    call(E.Battle_PlayerIntroCinematicDone, [0, 0]);
    call(E.Battle_PlayerIntroCinematicDone, [1, 0]);
    turns(ctl);
    return result(job);
  }

  return { runBattle: runBattle, reseed: reseed, begin: begin, call: call, turns: turns, result: result,
           turn: function () { return st ? st.turns : 0; }, battle: env.battle,
           events: function () { return st ? st.events : []; } };
}

// Node: the script in a vm context; a turn the script never finishes is an error, not a hang (10 s; a turn takes ms)
function makeEngine(scriptPath, setups) {
  var fs = require("fs"), path = require("path"), vm = require("vm");
  var compiled = new vm.Script(fs.readFileSync(scriptPath, "utf8"), { filename: "battleScript.js" });
  var TURN = new vm.Script(setups.bindings.entries.Battle_TryBeginNextTurn + "(0, true, false)");
  var mathProxy = Object.create(Math);
  var ctx = { console: console, Math: mathProxy };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "duk_sort.js"), "utf8"), ctx, { filename: "duk_sort.js" });
  return makeEngineCore(setups, {
    ctx: ctx,
    runScript: function () { compiled.runInContext(ctx); },
    runTurn: function () { TURN.runInContext(ctx, { timeout: 10000 }); },
    setRandom: function (fn) { mathProxy.random = fn; },
    battle: function () { return ctx.P; },  // a classic script: its top-level var is the context's
  });
}

// an embedded V8 without Node (mini-racer): the script compiled once as a function on the global object. It is
// strict, so its declarations stay inside that function: the entry points the native side calls are exported to the
// global object at its end (the script itself unchanged). duk_sort.js must already be loaded.
// extra: more of the script's own names to export (lookahead.js: the AI classes smart_ai injects)
function makeEngineGlobal(setups, scriptText, extra) {
  var G = Function("return this")();
  var exports = Object.keys(setups.bindings.entries).map(function (k) { return setups.bindings.entries[k]; })
    .map(function (g) { return ";typeof " + g + "!=='undefined'&&(__engineGlobal." + g + "=" + g + ")"; }).join("")
    + (extra || []).map(function (g) { return ";__engineGlobal." + g + "=" + g; }).join("")
    + ";__engineGlobal.__battle=P";  // the script's battle object (lookahead.js reads the acting unit and its options)
  var run = new Function("__engineGlobal", scriptText + exports);  // not "G": the script has a G of its own
  var TURN = setups.bindings.entries.Battle_TryBeginNextTurn;
  return makeEngineCore(setups, {
    ctx: G,
    runScript: function () { run(G); },
    runTurn: function () { G[TURN](0, true, false); },
    setRandom: function (fn) { Math.random = fn; },
    battle: function () { return G.__battle; },
  });
}

if (typeof module !== "undefined") module.exports = { makeEngine: makeEngine, makeEngineCore: makeEngineCore, makeEngineGlobal: makeEngineGlobal, rng: rng, lcg: lcg };
