// The lookahead defender's planner (battle_server/lookahead.py). Runs next to engine_core.js in an embedded V8 (mini-racer), on a battle the
// original engine is playing: the battle is replayed from the native side's recorded entry calls (the server's
// script records them), which reaches the same state, then each option is played on for a few turns, every later
// decision the stock AI's, on fresh random numbers.
//
// A manual player's turn (the script's aj, Battle_UseAbility_V2): while one of its units acts it may cast a spell
// from its hand (source type 2, caster the player; the unit keeps its turn), then the unit casts (source type 1,
// which ends the turn). The planner decides both, spell first, as the training tools' lookahead decides both kinds.
//
// laInit(bindings, scriptText): the engine (makeEngineGlobal) on the planner's script (the server's battle script
//   with SmartAi's classes injected: their option list is the one the lookahead was measured with).
// laPlan(req) -> JSON {spell: null | {ability, target, options, values, best},
//                      unit, options: [{ability, target}], values: [...], best}
//                 or {none: reason, spell: ...} (the spell, if one is worth casting, still stands)
//   req: {calls: [[g, args], ...], seed, player, team, players: [ids], horizon, rollouts, halving, host_ai, topk, peek}
//   topk (the planner's script has a search model, __laScore): only the model's topk best unit options are tried
//   host_ai (the planner's script has a rollout model): in each try, once the battle is replayed, the player's AI is
//   that AI (the host AI, smart_ai.inject_host_ai): its units' abilities are the model's picks, its
//   spells stock En's. Not before: the replay asks a manual player's AI too (laUseHostAi).
"use strict";

var LA = null;
var SOURCE_UNIT = 1, SOURCE_PLAYER = 2;  // the script's yt.su / yt.ku

function laInit(bindings, scriptText) {
  LA = { eng: makeEngineGlobal({ bindings: bindings, battles: {} }, scriptText, ["_SmartAiP0", "_HostAi", "__laScore"]),
         E: bindings.entries };
  for (var g in bindings.externs) if (bindings.externs[g] === "Extern_AbilityUseAborted_V2") LA.ABORTED = g;
  if (!LA.ABORTED) throw new Error("bindings have no Extern_AbilityUseAborted_V2");
}

function laModelHost(kind) { return kind === 0 ? -2 : -1; }  // the host AI: the model's ability, stock spells

// the battle as the engine played it: its recorded entry calls, each player with the AI it registered
function laReplay(req) {
  LA.eng.begin(req.seed, false, null);
  for (var i = 0; i < req.calls.length; i++) LA.eng.call(req.calls[i][0], req.calls[i][1]);
}

// the planned player's AI from now on: the host AI, the model playing its units' abilities. A manual player's AI is
// asked while the engine plays: a turn of its unit the player does not control (crowd-controlled: the script's
// Battle_TryBeginNextTurn plays it with the owner's AI) and the basic attack of a turn that ran out (its target), so
// registering the host AI for the replay would change those turns (the try would start from another state). The
// script keeps each player's AI on the battle (P.Nw[player], from Battle_RegisterPlayer; its AI is .Nv).
function laUseHostAi(req) {
  var G = Function("return this")(), ctl = laBattle().Nw[req.player];
  if (!ctl || !ctl.Nv || typeof G._HostAi !== "function") throw new Error("no AI of player " + req.player + " to swap");
  ctl.Nv = new G._HostAi();  // this run's class (the script runs again at each begin)
  G.__host = laModelHost;
}

function laBattle() { return Function("return this")().__battle; }

function laAi() { return new (Function("return this")()._SmartAiP0)(); }  // lists options (a manual player has no AI)

function laTargetId(x) { return x && x.Bn ? x.Bn() : 0; }  // untargeted: 0, the cast's unset target_unit

// the acting unit's options, as SmartAi lists them for stock En's pool (unit abilities with fg 0), keeping only the
// casts the script takes (laTakes: a special not charged, a silenced unit, a target it may not take are aborted);
// null when the acting unit is not the player's. `pre` re-applies what the turn already decided (the spell) after
// each replay.
function laOptions(req, pre) {
  var P = laBattle();
  var c = P && P.Jv();
  if (!c || c.F5() != req.player) return null;
  var abs = [];
  if (c.zt && c.zt.y3) for (var k in c.zt.y3) { var a = c.Nt(+k); if (a && 0 == a.fg) abs.push(a); }
  var unit = c.Bn(), ai = laAi(), raw = ai._opts(c, abs, false);
  var o = raw.map(function (x) { return { ability: x[0].fn, target: laTargetId(x[1]) }; });
  var order = o.map(function (x, i) { return i; });
  var G = Function("return this")();
  if (req.topk) {  // the search model's best first (then only topk)
    if (typeof G.__laScore !== "function") throw new Error("topk without a search model (__laScore)");
    var s = G.__laScore(ai._feats(c, raw, false));
    order.sort(function (a, b) { return s[b] - s[a] || a - b; });
  }
  var kept = [];
  for (var i = 0; i < order.length && !(req.topk && kept.length >= req.topk); i++) {
    var op = o[order[i]];
    laReplay(req);
    if (pre) pre();
    if (laTakes(function () { laCast(req, SOURCE_UNIT, unit, op); })) kept.push(op);
  }
  return { unit: unit, options: kept };
}

// the player's spells it can cast now (its hand, as the script's Kv lists them), each with every target, keeping
// only the casts the script takes: each option is cast once on the replayed battle and kept unless the script aborts
// it (aj calls Extern_AbilityUseAborted_V2 for every cast it refuses: wrong turn, not castable, a deployable that may
// not be cast again while one stands). A refused option would be a wasted decision and a refused cast in the engine.
function laSpellOptions(req) {
  var P = laBattle();
  var c = P && P.Jv();
  var pl = P && P.Y7 && P.Y7[req.player];
  if (!c || c.F5() != req.player || !pl || !pl.p8) return [];
  var abs = [];
  for (var i = 0; i < pl.p8.length; i++) if (pl.p8[i] && pl.p8[i].zt && pl.p8[i].zt.A8) abs.push(pl.p8[i].zt.A8);
  var opts = laAi()._opts(pl, abs, true).map(function (x) { return { ability: x[0].fn, target: laTargetId(x[1]) }; });
  return opts.filter(function (op) {
    laReplay(req);
    return laTakes(function () { laCast(req, SOURCE_PLAYER, req.player, op); });
  });
}

// whether the script takes the cast `cast` makes (no Extern_AbilityUseAborted_V2 while it runs)
function laTakes(cast) {
  var G = Function("return this")(), stub = G[LA.ABORTED], aborted = false;
  G[LA.ABORTED] = function () { aborted = true; return stub.apply(this, arguments); };
  try { cast(); } finally { G[LA.ABORTED] = stub; }
  return !aborted;
}

function laCast(req, source, id, op) {
  LA.eng.call(LA.E.Battle_UseAbility_V2, [req.player, source, id, op.ability, op.target, 0]);
}

function laScore(r, team) {
  var margin = team === 0 ? r.hp0 - r.hp1 : r.hp1 - r.hp0;
  if (!r.ended) return margin;
  return margin + 0.5 * (r.winner === team ? 1 : -1);
}

// one try: the battle replayed, `act` applied (the decision's option, after what is already decided), then played on
// for the horizon by the AI (the planned player's: the model's, with req.host_ai) on rollout r's fresh random numbers.
// They start before the cast: the replayed battle's own numbers are the dice the real cast will roll, which a try does
// not know. req.peek (the high AI level): they start after it, so each try's cast rolls the real cast's dice (two
// thirds of the planner's gain over the imitation model, measured).
function laTry(req, act, r, salt) {
  var seed = (req.seed * 7919 + (req.calls.length + salt) * 104729 + r * 15485863 + 1) >>> 0;
  laReplay(req);
  if (!req.peek) LA.eng.reseed(seed, false);
  act();
  if (req.host_ai) laUseHostAi(req);  // before the AIs are enabled: that plays the acting unit's turn if it still has one
  if (req.peek) LA.eng.reseed(seed, false);
  for (var p = 0; p < req.players.length; p++) LA.eng.call(LA.E.Battle_EnablePlayerAi, [req.players[p], true]);
  LA.eng.turns({ stopAt: req.horizon });
  return laScore(LA.eng.result(null), req.team);
}

// each of n options' value (act(k) applies option k): rollouts tries each, or with req.halving the same budget by
// successive halving: in rounds the options still in share what is left, then the better half stays
function laValues(req, n, act, salt) {
  var sum = [], cnt = [], k, j;
  for (k = 0; k < n; k++) { sum.push(0); cnt.push(0); }
  if (!req.halving || n <= 2) {
    for (k = 0; k < n; k++) for (var r = 0; r < req.rollouts; r++) { sum[k] += laTry(req, act(k), r, salt); cnt[k]++; }
  } else {
    var rounds = Math.ceil(Math.log(n) / Math.LN2), budget = n * req.rollouts, alive = [];
    for (k = 0; k < n; k++) alive.push(k);
    for (var round = 0; round < rounds && alive.length > 1; round++) {
      var per = Math.max(1, Math.floor(budget / ((rounds - round) * alive.length)));
      for (j = 0; j < alive.length; j++) {
        k = alive[j];
        for (var q = 0; q < per; q++) { sum[k] += laTry(req, act(k), cnt[k], salt); cnt[k]++; budget--; }
      }
      alive.sort(function (a, b) { return sum[b] / cnt[b] - sum[a] / cnt[a]; });
      alive = alive.slice(0, Math.ceil(alive.length / 2));
    }
  }
  var values = [], best = -1;
  for (k = 0; k < n; k++) {
    values.push(cnt[k] ? sum[k] / cnt[k] : -Infinity);
    if (best < 0 || values[k] > values[best]) best = k;
  }
  return { values: values, best: best };
}

function laPlan(req) {
  laReplay(req);
  var P = laBattle(), acting = P && P.Jv();
  if (!acting || acting.F5() != req.player) return JSON.stringify({ none: "not this player's unit's turn" });
  // the spell: each castable spell and target, or none (option 0), played on as the unit's turn then goes
  var spells = laSpellOptions(req);
  var spell = null;
  if (spells.length) {
    var sv = laValues(req, spells.length + 1, function (k) {
      return function () { if (k > 0) laCast(req, SOURCE_PLAYER, req.player, spells[k - 1]); };
    }, 0);
    if (sv.best > 0) {
      var s = spells[sv.best - 1];
      spell = { ability: s.ability, target: s.target, options: spells, values: sv.values, best: sv.best };
    }
  }
  var before = function () { if (spell) laCast(req, SOURCE_PLAYER, req.player, spell); };
  // the unit's options after the spell (which may have ended the turn: a stun on itself)
  laReplay(req);
  before();
  var first = laOptions(req, before);
  if (!first || first.options.length === 0) return JSON.stringify({ none: "no option", spell: spell });
  var uv = laValues(req, first.options.length, function (k) {
    return function () { before(); laCast(req, SOURCE_UNIT, first.unit, first.options[k]); };
  }, 1);
  return JSON.stringify({ spell: spell, unit: first.unit, options: first.options, values: uv.values, best: uv.best });
}
