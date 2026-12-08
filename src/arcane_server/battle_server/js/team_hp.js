// Each team's remaining health: what a lookahead's try is scored by (engine_core.js result: the server's planner and
// the training tools; insearch.js: the search inside the client's script). One definition, read through battle_api.js
// (__B: the script's objects by what they are); ES5 (the client's engine is Duktape).
//
// A team's positions are the templates its waves place: every template in a spawn point of the director's waves.
// That is every squad unit in PvP (wave 0: both squads; exactly the templates with a squad position) and in PvE the
// player's squad and every enemy wave, later waves included; a summon's template is in no wave.
// - a position of a spawned point: the health of the unit on the field with that persistent id, spawned NORMAL (a
//   copy is COPY, a summon SUMMON), alive and not gone (dead or fled); a revive fills it again; none: 0
// - a position of a point not spawned yet (a later wave): the health its template will spawn with
// A team's health is the mean over its positions (so in PvE, with more enemy positions than the player's, a kill is
// worth less than a loss: tries play defensively).
//
// At the battle's end the script marks every unit of the teams that did not win gone (the end's sweep), whatever
// their health (a timeout, a draw, a surrender), and drops its director: the health is the one just before that
// sweep, and the waves stay known (teamHpInstall).
//
// The battle outcome the native side reports is its own bookkeeping, not this: it keeps a fled unit alive at its
// health and a revived one at the health it died with (measured), so it is not compared with.
var __B = typeof __B !== "undefined" ? __B : require("./battle_api.js");

function __teamHpClamp(x) { return Math.max(0, Math.min(1, x)); }

function __teamHpWaves(P) {  // [{point, template}] of every wave's spawn points (the director after the end's sweep too)
  var out = [], waves = __B.waves(__B.director(P) || P.__teamHpDirector), w, p, k;
  for (w = 0; w < waves.length; w++) {
    var points = __B.spawnPoints(waves[w]);
    for (p = 0; p < points.length; p++) {
      var ts = __B.pointTemplates(points[p]);
      for (k = 0; k < ts.length; k++) out.push({ point: points[p], template: ts[k] });
    }
  }
  return out;
}

function __teamHpFighters(P) {  // {persistent id: [the health of each of its live NORMAL units]}
  var out = {}, units = __B.fieldUnits(P), i;
  for (i = 0; i < units.length; i++) {
    var u = units[i];
    if (__B.unitKind(u) !== __B.KIND.NORMAL || !__B.isAlive(u) || __B.isGone(u)) continue;
    var id = __B.persistentId(__B.template(u));
    (out[id] = out[id] || []).push(__teamHpClamp(__B.healthFraction(u)));
  }
  return out;
}

function __teamHpPositions(P) {  // {persistent id: [team, health]} over the positions
  var pos = {}, fighters = __teamHpFighters(P), waves = __teamHpWaves(P), i;
  for (i = 0; i < waves.length; i++) {
    var z = waves[i].template, id = __B.persistentId(z), team = __B.templateTeam(z) === 1 ? 1 : 0;
    var health = !__B.pointSpawned(waves[i].point) ? __teamHpClamp(__B.startHealth(z))
      : fighters[id] ? Math.max.apply(null, fighters[id]) : 0;
    pos[id] = [team, health];
  }
  return pos;
}

function __teamHpLive(P) {  // [team 0's, team 1's] now
  var pos = __teamHpPositions(P), sum = [0, 0], n = [0, 0], k;
  for (k in pos) { sum[pos[k][0]] += pos[k][1]; n[pos[k][0]]++; }
  return [n[0] ? sum[0] / n[0] : 0, n[1] ? sum[1] / n[1] : 0];
}

function __teamHp(P) {  // [team 0's, team 1's]: at the end, before the end's sweep
  return P.__teamHpEnd ? P.__teamHpEnd.slice() : __teamHpLive(P);
}

// once per battle, on its battle object: the health just before the end's sweep (and its director, which the sweep
// drops), and every spawn the battle makes or refuses, by persistent id with the kinds it spawned as. On P itself, so
// a search's snapshot and restore of the battle take them back with the rest.
function __teamHpInstall(P) {
  P.__teamHpSpawns = {};
  __B.beforeEndSweep(P, function () { P.__teamHpEnd = __teamHpLive(P); P.__teamHpDirector = __B.director(P); });
  __B.onSpawn(P, function (unit, slot) {
    var z = unit && __B.template(unit);
    if (!z) return;
    var id = __B.persistentId(z), s = P.__teamHpSpawns[id] || (P.__teamHpSpawns[id] = { refused: 0, kinds: {} });
    if (slot) s.kinds[__B.unitKind(unit)] = true; else s.refused++;
  });
}

// why the score cannot be trusted now, or null: a team without positions; a squad template in no wave; a template in
// two points; a position of a spawned point never made a NORMAL unit (its spawn refused, or its type of another kind:
// it would read 0 for no reason the battle shows; a COPY of it says nothing of it); two live NORMAL units of one
// position (a unit that spawns itself again, or a copy spawned again at its type's kind)
function __teamHpCheck(P) {
  var waves = __teamHpWaves(P), spawns = P.__teamHpSpawns || {}, seen = {}, n = [0, 0], bad = [], i, k;
  for (i = 0; i < waves.length; i++) {
    var z = waves[i].template, id = __B.persistentId(z), s = spawns[id];
    if (seen[id]) bad.push(id + ":in two points");
    seen[id] = true;
    n[__B.templateTeam(z) === 1 ? 1 : 0]++;
    if (__B.pointSpawned(waves[i].point) && !(s && s.kinds[__B.KIND.NORMAL])) {
      bad.push(id + ":never a normal unit" + (s && s.refused ? " (refused)" : ""));
    }
  }
  if (!n[0] || !n[1]) bad.push("a team without positions (" + n[0] + ", " + n[1] + ")");
  var templates = __B.templates(P);
  for (k in templates) {
    if (templates[k] && __B.squadPosition(templates[k]) > 0 && !seen[k]) bad.push(k + ":a squad template in no wave");
  }
  var fighters = __teamHpFighters(P);
  for (k in fighters) if (seen[k] && fighters[k].length > 1) bad.push(k + ":" + fighters[k].length + " on the field");
  return bad.length ? "team health cannot be trusted: " + bad.join(", ") : null;
}

if (typeof module !== "undefined") {
  module.exports = { teamHpPositions: __teamHpPositions, teamHpLive: __teamHpLive, teamHp: __teamHp,
                     teamHpInstall: __teamHpInstall, teamHpCheck: __teamHpCheck };
}
