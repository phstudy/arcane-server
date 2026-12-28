// The battle script's own objects, by what they are: the one place that knows the script's minified names (they change
// with the content's script; every other file reads the battle through these). ES5, global functions (the client's
// engine is Duktape; insearch.py injects this file into the battle script). P is the script's battle object (its top-level `P`).
//
// The battle
//   P.Y4: the field, by slot (a unit's Bn() / fn); a slot empties when its unit is taken off (Xv: a unit marked
//     gone) and the next spawn takes the first empty one (Wl)
//   P.Yt: the unit templates, by persistent id (ez): Battle_RegisterUnit_V2 -> the player's O8; squad units, wave
//     enemies and the templates summons spawn from alike
//   P.dv: the director: the waves (ma); b4 registers a wave (an Lo), k4 puts a template into one of its spawn points
//     (Ja()[point].yt -> the point's `ut`), Vt spawns a point's templates (sets its `st`); p4 attaches a wave event
//     (Vo.S4: none spawns, two kill through Z5). The end's sweep (v4) drops it (dv = undefined).
//   P.v4(winner): the end's sweep: every unit of the teams that did not win marked gone (E7), before
//     Extern_BattleEnded_V2
//   P.Jv(): the unit whose turn it is, until its turn ends (undefined: none, the next turn may begin)
//   P.Wl(unit, spot, ...): spawn a unit onto the field: its slot id, or 0 when refused (the team cap, the spot taken)
//   P.Ct(template, spot, ...): spawn from a template (through Wl) at its type's kind: waves (Vt), revives (Ll),
//     abilities' summons (their Zt template)
//   P.zl(unit, spot, ...): spawn a copy of a unit (its template, kind COPY)
//   P.Ll(deadUnit, ...): revive a unit that died revivable (P.Rw) from its own template
// A unit (H, its data in xn: U)
//   zt: its template; bx: the kind it spawned as; lt(): its team; Bn(): its slot; Kr(): alive (hp > 0);
//   s2(): health / max health; xn.x7(): marked gone (death E7 via Z5, flight p7 via o3); t3(): a squad unit (kind
//   NORMAL with a squad position: PvP only, a PvE bootstrap sets no squad position); B5(): counts as fighting (false:
//   class RH, a summoned object)
// A template (Gt)
//   ez: its persistent id; aa: its squad position (PvP squads 1..10; 0: a PvE unit, a summon's template); Et: its
//   player (Et.ad: the team); ar: the health it spawns with (Wl: J6, max(max hp * ar, 1))

var __B = {
  KIND: { NORMAL: 0, SUMMON: 1, OBJECT: 2, KIND3: 3, COPY: 4 },  // Kt: k7, y9, L3, ru, U9

  // the field
  fieldUnits: function (P) { var out = [], i; for (i = 0; i < P.Y4.length; i++) if (P.Y4[i]) out.push(P.Y4[i]); return out; },
  actingUnit: function (P) { return P.Jv(); },  // whose turn it is (undefined between turns)
  // a unit
  template: function (u) { return u.zt; },
  unitKind: function (u) { return u.bx; },
  unitTeam: function (u) { return u.lt(); },
  isAlive: function (u) { return u.Kr(); },
  isGone: function (u) { return u.xn.x7(); },  // marked gone: dead or fled (taken off the field at the turn's end)
  healthFraction: function (u) { return u.s2(); },
  // a template
  persistentId: function (z) { return z.ez; },
  squadPosition: function (z) { return z.aa; },
  templateTeam: function (z) { return z.Et.ad; },
  startHealth: function (z) { return z.ar; },
  templates: function (P) { return P.Yt; },  // by persistent id
  // the director's waves
  director: function (P) { return P.dv; },
  waves: function (director) { return (director && director.ma) || []; },
  spawnPoints: function (wave) { return wave ? wave.Ja() : []; },
  pointTemplates: function (point) { return (point && point.ut) || []; },
  pointSpawned: function (point) { return !!point.st; },

  // hooks on a battle (own properties of P: a search's snapshot and restore of the battle take them back with it)
  beforeEndSweep: function (P, fn) {  // fn() just before the end's sweep (P.v4)
    var sweep = P.v4;
    P.v4 = function () { fn(); return sweep.apply(this, arguments); };
  },
  onSpawn: function (P, fn) {  // fn(unit, slot id or 0 when refused) after every spawn the battle tries (P.Wl)
    var spawn = P.Wl;
    P.Wl = function (unit) { var id = spawn.apply(this, arguments); fn(unit, id); return id; };
  }
};

if (typeof module !== "undefined") module.exports = __B;
