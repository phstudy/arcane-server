"""Fixes to abilities that do not do what they say (battle_script.FIXES appends them to its own): slips in the
battle script such as a missing bracket, a row that is never read or the wrong unit asked. A wording that is only
loose is no slip: there the script stays as it is.

Each entry: (name, snippet that appears once in the original script, replacement, why). The comment above it says what
was measured before and after. They are applied in this order, after the fixes in battle_script.py. Entries of one
ability often belong together.
"""

from __future__ import annotations

ABILITY_FIXES: tuple[tuple[str, str, str, str], ...] = (
    # Aladdin
    # Aladdin, special B (I8), raids only: the steal ran for the target alone. It now runs for every opponent. Three
    # opponents at 50%: 50/40/50 before, 40/40/40 after; teammates went from 10% to 15% before, 25% after. Outside
    # raids nothing changes.
    (
        "aladdin-carpet-raid-steal",
        '(this.yrt(t,this._rt),',
        '(this.vt.$r(this.on(),!0).forEach(function(t){this.yrt(t,this._rt)},this),',
        "In raids the speed meter is stolen only from the target, not from each opponent.",
    ),
    # Aladdin, basic (m8), raids only: to avoid repeating a repeat, the code asked whether the acting place is 0, but
    # the engine swaps in a random free place. Same defect as in Elizabeth Swann's basic. The repeat now carries a
    # mark and the mark is tested. The Magic steal and Tactics belong to the repeat and come back with it. 400 basics
    # with a teammate on place 0: 0 repeats before; 400 after against a normal opponent, 198 against the boss (50%).
    # With place 0 free 400 in both, and 52 repeats repeated again before, 0 after. Outside raids and as an assist:
    # none. (Part 1 of 2.)
    (
        "aladdin-basic-repeat-1",
        'h.nn()==_.Un&&0==h.$t()&&(!n.v2()',
        'h.nn()==_.Un&&!h.context.wu&&(!n.v2()',
        "The raid repeat depends on the board place number, so it is lost when place 0 is taken.",
    ),
    # Aladdin, basic (m8), raids only: to avoid repeating a repeat, the code asked whether the acting place is 0, but
    # the engine swaps in a random free place. Same defect as in Elizabeth Swann's basic. The repeat now carries a
    # mark and the mark is tested. The Magic steal and Tactics belong to the repeat and come back with it. 400 basics
    # with a teammate on place 0: 0 repeats before; 400 after against a normal opponent, 198 against the boss (50%).
    # With place 0 free 400 in both, and 52 repeats repeated again before, 0 after. Outside raids and as an assist:
    # none. (Part 2 of 2.)
    (
        "aladdin-basic-repeat-2",
        'h.vt.Z3(i,h.Nt(),n,-1),i.x2(h.kit)',
        'h.vt.Z3(i,h.Nt(),n,-1,_.Un,!0,h),i.x2(h.kit)',
        "The raid repeat depends on the board place number, so it is lost when place 0 is taken.",
    ),
    # Alice
    # KT.Ou, Alice switching form at turn start: Shrink got the values of Grow (its Evasion bonus was the Tenacity
    # one). aci, which sets the first form, has them right. Second turn, Grow: Tenacity +10% before, +25% after; third
    # turn, Shrink: Evasion +25% before, +10% after; the first turn was right.
    (
        "alice-shrink-values",
        'new rO(n,i)',
        'new rO(r,t)',
        "From her second turn on, Grow and Shrink had each other's values.",
    ),
    # KT.Ou, the other form: Grow got the Evasion share as its Tenacity bonus. Second turn, Grow: Tenacity +10%
    # before, +25% after; third turn, Shrink: Evasion +25% before, +10% after; the first turn was right.
    (
        "alice-grow-values",
        'new iO(r,i)',
        'new iO(n,i)',
        "From her second turn on, Grow and Shrink had each other's values.",
    ),
    # nO, Alice's revive: full Health is meant for the first defeat only, but the flag for it (sci) lives on the unit
    # and a revive builds a new unit where it is set again. Carry it over. Health after defeat 1, 2, 3: 100, 100, 100%
    # before; 100, 60, 60% after.
    (
        "alice-second-revive",
        'return S=t,this.Zn(0,function(){S&&(S.Vn(zFt.b5i',
        'return t.sci=S.sci,S=t,this.Zn(0,function(){S&&(S.Vn(zFt.b5i',
        "Every revive restored all Health, not only the first.",
    ),
    # Anger
    # yF, Anger's special A: wrong status class. Fw is Critical Chance Up, WRt is Crit Power Up, with the same turns.
    # Crit chance 19 to 44% before, unchanged after; crit power 1.9 before, 2.9 after.
    (
        "anger-crit-power-up",
        'new Fw(this.eIi)',
        'new WRt(this.eIi)',
        "He gained Critical Chance Up where the description promises Crit Power Up.",
    ),
    # HF, Anger's passive: the chance for Haste read the row with its turns (2, so always). Yfr is the chance row,
    # read by nothing before. Chance asked 200% before, 60% after (top level); with failing rolls Haste came anyway
    # before, not after.
    (
        "anger-haste-chance",
        's.HIi=n1t.BIi(',
        's.HIi=n1t.Yfr(',
        "Haste was certain because the turns were read as its chance.",
    ),
    # Anna
    # UC.jkn used h1t.Rkn (50-60%) instead of the never read h1t.kcr (25%). Measured over 100 evenly spread dice when
    # Elsa is hit: 60 counterattacks, now 25; hits on others 0; the assist chance of the basic is still 60%.
    (
        "anna-counter-chance",
        't.jkn=h1t.Rkn(',
        't.jkn=h1t.kcr(',
        "The counterattack read the row of the assist chance.",
    ),
    # Ariel
    # Class Rj heals in 5 parts; the limit Xbi and the crit bonus Zbi were divided by 5 together with the amount.
    # Measured at 60% / 10%: +2% and only below 12% health before; now +10% on each part below 60%, nothing at 65%.
    (
        "ariel-heal-threshold-and-crit",
        's.Xbi=S1t.Ybi(s.Nt().cv,s.on())/s.Gbi,s.Zbi=S1t.$bi(s.Nt().cv,s.on())/s.Gbi',
        's.Xbi=S1t.Ybi(s.Nt().cv,s.on()),s.Zbi=S1t.$bi(s.Nt().cv,s.on())',
        "The health limit and the Critical Heal bonus were divided by the five heals, like the heal amount.",
    ),
    # Class Fj: the bonus was uMi x offense for each effect, but the ability deals 3 to 6 x offense; every other
    # ability with this text multiplies its own damage. Measured at a row of 20%: 3 Helpful effects gave +10%, now
    # +60%; one gives +20%, none leaves the damage unchanged.
    (
        "ariel-damage-per-helpful-effect",
        '(r.uMi*r.on().Zr().as)',
        '(r.uMi*r.iMi)',
        "The bonus per Helpful effect was a share of Ariel's Offense and not of the damage of this ability.",
    ),
    # Barley
    # kP (Ready for Action!): splice without a count drops everybody behind the picked teammate. Measured with two
    # teammates at level 5: picking the first gave 1 assist, picking the last gave 2. Now 2 every time; with one
    # teammate able to assist still 1.
    (
        "barley-assists-splice",
        'U2(s.context,n),r.splice(r.indexOf(i))',
        'U2(s.context,n),r.splice(r.indexOf(i),1)',
        "The first teammate called to assist threw all teammates behind him out of the list, so often fewer assists than promised.",
    ),
    # Bashful
    # zj, Bashful's basic attack: after the hit the crit branch added Break to the hit's effect list, which was
    # already spent. It is now applied to the target. Crit: 1 Break before, 3 now (level 4 rows 1 + 2); no crit 1;
    # never above 7.
    (
        "bashful-crit-break",
        'u=new RRt(!0);n.push(u),h++',
        'u=new RRt(!0),o.ri(b,u),h++',
        "The extra Break for a critical strike was put on a list that had already been used.",
    ),
    # zj. Belongs to bashful-crit-break. Measured on a crit with the basic attack at level 5 and the passive at 7 / 4
    # / 1 / locked: 4 / 3 / 2 / 1 Break.
    (
        "bashful-crit-break-level",
        'x=oft.kMi(this.Nt().cv,this.on())',
        'x=this.on()instanceof qj?oft.kMi(this.on().G5(this.on().tit),this.on()):0',
        "The extra Break of a crit is the passive's row but was read with the level of the basic attack.",
    ),
    # zj: the same slip as bashful-crit-break-level, one line before it.
    (
        "bashful-stealth-reduction-level",
        'l=oft.MMi(this.Nt().cv,this.on())',
        'l=this.on()instanceof qj?oft.MMi(this.on().G5(this.on().tit),this.on()):0',
        "The damage reduction of the passive's Stealth was read with the level of the basic attack.",
    ),
    # Baymax
    # iw, Patient: the 6th constructor argument (1 = 100% Speed Meter for Baymax on the patient's defeat) was never
    # stored; Bu read D6t = 0. Patient defeated: Speed Meter 0% before, 100% now; another teammate defeated: 0%.
    (
        "baymax-patient-speed-meter",
        't.H6t=i,t.B6t=r,t.A6t=u,t}',
        't.H6t=i,t.B6t=r,t.A6t=u,t.D6t=s||0,t}',
        "The Patient status never stored its Speed Meter value, so Baymax gained 0%.",
    ),
    # Zd.H0, Baymax's passive: the filter listed two of the four promised effects. After the trigger Charm and Sleep
    # stayed before, gone now; Defense Down stays.
    (
        "baymax-cleanse-charm-sleep",
        'this.c2(function(t){return t instanceof Iw||t instanceof PA})',
        'this.c2(function(t){return t instanceof Iw||t instanceof PA||t instanceof Nt||t instanceof qa})',
        "The cleanse of his passive removed Stun and Silence but not Charm and Sleep.",
    ),
    # Belle
    # Wv.Uut gave the opponent a copy and left the original on Belle; the other reflecting unit in the script (y8)
    # removes it. Measured: Offense Down on both before, only on the opponent now. Roll lost, or the opponent is
    # immune: she keeps it as before. Her once-per-turn guard stays, so two Belles do not reflect for ever. The
    # reflection comes 1.2 s later: an effect cleansed in between is not removed a second time.
    (
        "belle-reflect-removes",
        'o.ri(o.Pn,i)&&0<o.snt.MW',
        'o.ri(o.Pn,i)&&(t.iet[n].c0()||t.iet[n].g0(),0<o.snt.MW)',
        "Belle kept the Harmful effect she reflected.",
    ),
    # Big Baby
    # sp.Qit, Big Baby's passive: `e` is the extra turn, 0 outside Club Conquest. One change in four edits
    # (big-baby-club-conquest-*). Offense Up in Club Conquest 1 turn before, 2 now; elsewhere 1.
    (
        "big-baby-club-conquest-row",
        'n=(r.ujt,r.Atn,0),i=r.vt.G4()',
        'e=0,n=0,i=r.vt.G4()',
        "The extra turn for Club Conquest was read and thrown away.",
    ),
    # sp.Qit: keeps the row ytn instead of only evaluating it; see big-baby-club-conquest-row.
    (
        "big-baby-club-conquest-found",
        '{r.ytn,r.ytn;break}',
        '{e=r.ytn;break}',
        "Remembers the extra turn when the battle is in Club Conquest.",
    ),
    # sp.Qit: Offense Up with the extra turn; see big-baby-club-conquest-row.
    (
        "big-baby-club-conquest-offense-up",
        'var t=new rt(r.ujt);r.ri',
        'var t=new rt(r.ujt+e);r.ri',
        "Offense Up lasts the extra turn.",
    ),
    # sp.Qit: Haste (highest level only) with the extra turn; see big-baby-club-conquest-row.
    (
        "big-baby-club-conquest-haste",
        '(t=new K(r.Atn)',
        '(t=new K(r.Atn+e)',
        "Haste lasts the extra turn.",
    ),
    # up.cQ, Big Baby's special B: one hit object serves all targets and kept its ignored defense. It is now set anew
    # for each target. First of three targets taunts: 20% ignored on all three before, only on the taunting one now.
    (
        "big-baby-ignore-defense-only-taunting",
        'h.e2(J)&&0<o.mtn&&r.Rc(o.mtn)',
        'r.Rc(h.e2(J)&&0<o.mtn?o.mtn:0)',
        "Once a taunting target was hit, the targets after it lost defense as well.",
    ),
    # Big Bad Wolf
    # Class kp hits all opponents and is told of a defeat inside un(); it has to know which unit was hit. The unit is
    # stored just before the hit; the next entry reads it.
    (
        "big-bad-wolf-huff-remember-hit",
        's.un(i,r));i==h&&u.r5&&s.on().x2(s.Enn)',
        's.un(s.knn=i,r));i==h&&u.r5&&s.on().x2(s.Enn)',
        "Huff and Puff did not remember which opponent it was hitting.",
    ),
    # Class kp.jt (called on every defeat) tested On(), the chosen target. Measured: a Hero defeated beside a target
    # that is no Hero gave no Magic, now 1 grant; a defeated opponent that is no Hero beside a Hero target gave Magic,
    # now none. Needs the entry above.
    (
        "big-bad-wolf-huff-defeated-hero",
        't.prototype.jt=function(){var t=this.on(),n=this.On();n&&t instanceof xp',
        't.prototype.jt=function(){var t=this.on(),n=this.knn||this.On();n&&t instanceof xp',
        "On a defeat with Huff and Puff the chosen target was checked for Hero and not the defeated opponent.",
    ),
    # Bruno Madrigal
    # Ev.Tt tested $t(), a random free place on the board for a normal turn (8 and 4 seen in a real battle), so the
    # roll was mostly never made. Measured with a winning roll: place 8, 4 or none: no repeat before, one repeat on
    # another opponent after; place 0: one both; failing roll: none both.
    (
        "bruno-repeat-any-place",
        '0==this.$t()&&r.x2(this.g$.Dht)',
        '!this.context.wu&&r.x2(this.g$.Dht)',
        "The repeat was only possible when a random board place happened to be 0.",
    ),
    # Belongs to bruno-repeat-any-place: the repeat carries Bruno as its starter. Measured: the repeat itself at place
    # 0 repeated again before, never after.
    (
        "bruno-repeat-only-once",
        'this.vt.Z3(r,this.Nt(),t,-1)',
        'this.vt.Z3(r,this.Nt(),t,-1,_.Un,!0,r)',
        "Marks the repeated attack so that it does not repeat again.",
    ),
    # Captain Gantu
    # rH.wut, Captain Gantu's special B: the bonus changed the damage shared by the whole loop. First opponent with
    # Defense Down: 11029 to all before, 11029 / 10027 / 10027 now.
    (
        "captain-gantu-bonus-per-target",
        'u=(r.e2($)&&(t*=1+s.Mg),new U(t).Dc(W.v5).Jc())',
        'u=new U(r.e2($)?t*(1+s.Mg):t).Dc(W.v5).Jc()',
        "The bonus against Defense Down also hit every later target and added up.",
    ),
    # Captain Hook
    # yA.ptt called U.Kc twice, and Kc replaces the list of effects of a hit. Measured at level 2 on Offense in Club
    # Conquest: Intimidate only, now Defense Down for 2 turns and Intimidate for 1. Level 1 (no Defense Down) and
    # other modes are unchanged.
    (
        "captain-hook-defense-down-club-conquest",
        '(r.Kc(this.on(),new lFt(this.wti,!0)),r.Gc())',
        '(r.Kc.apply(r,[this.on()].concat(0<this.cti?[new $(this.cti,!0)]:[],[new lFt(this.wti,!0)])),r.Gc())',
        "In Club Conquest the Intimidate replaced the Defense Down instead of being added to it.",
    ),
    # CA.k5 only tested the mode; the other half of the same sentence (all Peter Pan teammates, in HA) does look for
    # Smee. Measured without Smee: the passive started once at combat start, now not at all; with Smee unchanged.
    (
        "captain-hook-combat-start-needs-smee",
        '1==this.C4t&&this.zt.y3[this.qg]&&',
        '1==this.C4t&&this.vt.ud(this,!1,!1).some(function(t){return t instanceof $p})&&this.zt.y3[this.qg]&&',
        "The start at the beginning of combat did not check that Smee is a teammate.",
    ),
    # UA (Forty-Two Degrees): splice without a count drops everything from the picked effect to the end, not only the
    # picked one. Measured with three Helpful effects on the target at level 5 (2 copies): picking the first copied 1
    # effect, picking the last copied 2. Now always 2 different effects; with a single effect still 1.
    (
        "captain-hook-copy-two-effects",
        'a.ri(a.on(),i),u.splice(u.indexOf(n))',
        'a.ri(a.on(),i),u.splice(u.indexOf(n),1)',
        "The first Helpful effect that was copied threw all effects behind it out of the list, so often only one of the two was copied.",
    ),
    # Captain Hook (Peter Pan Event Boss)
    # I$ (Forty-Two Degrees of the unit C$, 7289459333728885): splice without a count, as in UA of the playable
    # Captain Hook. Measured with three Helpful effects on the target at level 5: picking the first copied 1, picking
    # the last copied 2. Now 2 every time; with a single effect still 1. This makes the enemy stronger.
    (
        "captain-hook-event-copy-two-effects",
        'c.ri(c.on(),i),u.splice(u.indexOf(n))',
        'c.ri(c.on(),i),u.splice(u.indexOf(n),1)',
        "The same slip in the own ability class of the event's Captain Hook: the first copied effect threw all effects behind it out of the list.",
    ),
    # Cheshire Cat
    # VE, Cheshire Cat's special A: the limit of turns was compared with the number of Mad effects on the target,
    # always 1, so every hit extended it. Now compared with the turns left. One use on a fresh target: 7 turns before,
    # 3 after.
    (
        "cheshire-cat-mad-limit",
        '(i=e.r2(function(t){return t instanceof xFt}).length)<n',
        '(i=Math.max.apply(Math,e.r2(function(t){return t instanceof xFt}).map(function(t){return t.Lu()})))<n',
        "Mad could be extended past its limit of 3 turns.",
    ),
    # CE, Cheshire Cat's special B: the roll for opponents who do not assist is there, the one for teammates (row _kr)
    # was missing. With every roll failing: both teammates Mad before, none after; when the roll succeeds they still
    # get it.
    (
        "cheshire-cat-teammate-mad-chance",
        'if(!o)for(n=0;n<f.g$.NNt',
        'if(!o&&c.x2(f.g$._kr))for(n=0;n<f.g$.NNt',
        "A teammate who did not assist always became Mad instead of with a chance.",
    ),
    # Chunk
    # xD.cQ never used u1t. Measured at level 1 with a failed roll: Offense Down before, none now; the chance asked is
    # 50%.
    (
        "chunk-offense-down-chance",
        'o.on().e2(K)&&(n=new Uw(o.h1t)',
        'o.on().e2(K)&&o.on().x2(o.u1t)&&(n=new Uw(o.h1t)',
        "Offense Down was certain with Haste; its chance was never rolled.",
    ),
    # xD.cQ never used lui. Measured at level 1 with a failed roll: Offense Up converted before, kept now; the chance
    # asked is 50%.
    (
        "chunk-convert-chance",
        'o.un(t,i).r5&&o.on().e2(N)',
        'o.un(t,i).r5&&o.on().e2(N)&&o.on().x2(o.lui)',
        "Converting a Helpful effect was certain with Defense Up; its chance was never rolled.",
    ),
    # Claude Frollo
    # Claude Frollo, special B (FC, the archer's own special A): it read a general row based on the archer's Offense,
    # while row {9} given to the archer was never read. It now uses row {9} like the archer's other two attacks. Per
    # hit 1.56 x Frollo's Offense before, 0.60 after. The other two stay at 0.50 and 0.80. This makes Frollo weaker.
    (
        "frollo-archer-special-damage",
        'n=t3t.g_n(this.Nt().cv,this.on()),',
        'n=i.g$.j_r,',
        "The archer uses a wrong damage row, about 2.6 times too strong.",
    ),
    # Cobra Bubbles
    # qT.ptt, Cobra Bubbles' basic attack: the loop over the target's Slow effects did nothing with them. Slow of 2
    # turns: 2 before, 3 after; a target without Slow gets 1 turn in both. The Slow is extended when the hit lands,
    # not when it is thrown: an evaded attack extends nothing.
    (
        "cobra-bubbles-extend-slow",
        'for(var s=0,h=u;s<h.length;s++)h[s]}else{u=new jw(this.XSn,!0);r.Kc(this.on(),u)}this.X$(t,i,this.ON,r,aNt.Ufi,void 0,function(t){i&&n.on().k2(',
        'var s=u}else{u=new jw(this.XSn,!0);r.Kc(this.on(),u)}this.X$(t,i,this.ON,r,aNt.Ufi,void 0,function(t){s&&t&&t.r5&&s.forEach(function(t){t.V0(n.XSn)}),i&&n.on().k2(',
        "Slow on an already slowed opponent was not extended.",
    ),
    # zT.gnt, Cobra Bubbles' special A: s2() is the share of Health he has; 1-s2() gave nothing at full Health. Bonus
    # at 100% and 25% Health: 0 and 75% before, 100 and 25% after.
    (
        "cobra-bubbles-potency",
        'n=1-r.on().s2(),t.p0(n)',
        'n=r.on().s2(),t.p0(n)',
        "The bonus Potency was his missing Health instead of his current Health.",
    ),
    # Cogsworth
    # Class Mg.T0: the bonus F3n was added for every unit in the else branch. Lumiere's twin passive tests the Kingdom
    # tag X.AQ. Measured at 45% + 30%, roll 0.6: a teammate without the tag was cleansed, now not; Rapunzel (Kingdom)
    # still is, Cogsworth's own group stays guaranteed.
    (
        "cogsworth-kingdom-cleanse-chance",
        'n=i.R3n:n+=i.F3n',
        'n=i.R3n:t.O2(X.AQ)&&(n+=i.F3n)',
        "The extra Cleanse chance for 'Kingdom' teammates was given to every teammate.",
    ),
    # Cruella
    # Bg.ptt. The filter returned after comparing the first effect only, and with no harmful effect on the target it
    # returned nothing, so only Continuous Damage was given. Measured on a clean target, 2 effects: Continuous Damage
    # twice before, two different effects now.
    (
        "cruella-prefers-missing-effects",
        'n<i.length;n++)return i[n].I0(t)?!1:!0}),v=this.snt.c7n',
        'n<i.length;n++)if(i[n].I0(t))return!1;return!0}),v=this.snt.c7n',
        "the filter compared only the target's first harmful effect",
    ),
    # Bg.ptt. The 1 stood inside indexOf and not in splice, so more or fewer entries than the picked one were dropped
    # and an effect could be given twice. Measured with cruella-prefers-missing-effects.
    (
        "cruella-effects-not-dropped",
        'd.push(r),a.splice(a.indexOf(r,1))',
        'd.push(r),a.splice(a.indexOf(r),1)',
        "a misplaced bracket dropped the wrong entries of the list",
    ),
    # Bg.ptt. Summoned Villains counted as teammates though the text says non-Summoned. Measured: with one of two
    # Villains summoned 2 effects before, 1 now; with two real ones 2 as before.
    (
        "cruella-counts-no-summoned",
        't==n.on()||!t.O2(X.W3))}).length,d=(0<this.snt.a7n',
        't==n.on()||!t.O2(X.W3)||t.M2())}).length,d=(0<this.snt.a7n',
        "summoned Villains were counted",
    ),
    # Ag. The 1 stood inside indexOf and not in splice, so the rest of the list was lost after a pick. Measured with 4
    # helpful effects and a row of 3: 1 to 3 moved by the roll before, always 3 now.
    (
        "cruella-transfers-three",
        'i.push(a),r.splice(r.indexOf(t,1))',
        'i.push(a),r.splice(r.indexOf(t),1)',
        "a misplaced bracket dropped the rest of the list after a pick",
    ),
    # Tg. Same slip in the passive: after a pick wrong units left the list, so one unit could be extended three times
    # and the others never. Measured with 3 units: turns 6,3,3 before, 4,4,4 now, on both sides.
    (
        "cruella-passive-extends-every-roll",
        't.Vn(G.SF,t,1),i.splice(i.indexOf(t,1))',
        't.Vn(G.SF,t,1),i.splice(i.indexOf(t),1)',
        "a misplaced bracket let one unit be picked again and again",
    ),
    # Tg. Same slip in the passive: after a pick wrong units left the list, so one unit could be extended three times
    # and the others never. Measured with 3 units: turns 6,3,3 before, 4,4,4 now, on both sides.
    (
        "cruella-passive-opponents-every-roll",
        'u.Vn(G.YR,u,1),o.splice(o.indexOf(u,1))',
        'u.Vn(G.YR,u,1),o.splice(o.indexOf(u),1)',
        "a misplaced bracket let one unit be picked again and again",
    ),
    # Daisy Duck
    # hC, Daisy Duck's special A: the row with how many Helpful effects to extend (fIr) was never read. Row 3,
    # teammate with four timed effects: four extended before, three after; an Evade without turns in front of them
    # does not count.
    (
        "daisy-duck-extend-count",
        'h<o.length;h++)o[h].V0(s)}a.ri(i,r)',
        'h<o.length&&h<a.snt.fIr;h++)o[h].V0(s)}a.ri(i,r)',
        "She extended every Helpful effect, not the promised number.",
    ),
    # hC, with the count above: skip effects that last until used, which cannot be extended. Row 3, teammate with four
    # timed effects: four extended before, three after; an Evade without turns in front of them does not count.
    (
        "daisy-duck-extend-timed",
        'var u=i.r2(function(t){return t.Qu()==Q.Wu}),s=a.snt.ebn;',
        'var u=i.r2(function(t){return t.Qu()==Q.Wu&&!t.l0()}),s=a.snt.ebn;',
        "Effects without turns do not use up the number to extend.",
    ),
    # Dale
    # Uk.cQ chose the Speed Meter part only with 0 Charged, while one Charged removes floor(1/2) = 0. Measured at
    # level 5 with 1 Charged: Speed Meter 85% stayed 85% before, 70% now. 0, 2, 3 and 5 Charged unchanged.
    (
        "dale-single-charged",
        '0<n?0<(t=Math.floor(n/r.g$.LOt))&&i.c2(function(t){return t instanceof it},t):',
        '0<(t=Math.floor(n/r.g$.LOt))?i.c2(function(t){return t instanceof it},t):',
        "A target with exactly one Charged lost neither the Charged nor Speed Meter.",
    ),
    # Darkwing Duck
    # aC.TEt did not look at the result of un() as the first hit (cQ) does. Measured with 4 Helpful effects and a
    # first hit that is no critical: 4 left, now 3; both critical: 3, now 2; without the follow up unchanged.
    (
        "darkwing-duck-follow-up-purge",
        't=new U(t).Dc(W.Gu).Oc(1),i.un(n,t),',
        't=new U(t).Dc(W.Gu).Oc(1),i.un(n,t).t5&&i.ri(n,new CFt(n,i.q9n)),',
        "The follow up attack is a guaranteed Critical Strike but its result was ignored, so it never purged.",
    ),
    # Dash
    # EC, Dash's passive: the loss lacked the number of Charged (h), and the gain was multiplied by the opponent's
    # meter (i). Both are now 1% per Charged, at most what the opponent has. 10 Charged, opponent at 50%: -1% / Dash
    # +5% before, -10% / +10% now; at 4%: +4%.
    (
        "dash-steal-speed-meter",
        'this.ri(n,new ST(this.g$.qMn)),this.ri(t,new st(this.g$.qMn*i*h))',
        'this.ri(n,new ST(this.g$.qMn*h)),this.ri(t,new st(Math.min(i,this.g$.qMn*h)))',
        "The opponent lost 1% whatever the number of Charged, and Dash got a share of a share.",
    ),
    # Demona
    # k_.Ou. It counted Villains tagged Downtown and forgot the Gargoyles, unlike her other abilities (yY or XX).
    # Measured with Goliath and Xanatos: 35% before, 45% now; without them 25% as before.
    (
        "demona-passive-counts-gargoyles",
        'return!!(t.mt(n)&&t.O2(X.W3)&&t.O2(X.nq))}).length,t=this.VKt+t*this.mKt;this.zt.y3[this.qg]&&Math.random()<t&&this.s3()',
        'return!(!t.mt(n)||!t.O2(X.yY)&&!t.O2(X.XX))}).length,t=this.VKt+t*this.mKt;this.zt.y3[this.qg]&&Math.random()<t&&this.s3()',
        "the Gargoyles were left out of the count",
    ),
    # k_. It read row {3} (0.1 at every level) instead of the never-read row {8}, which is 0 at level 1. Measured at
    # level 1: 35% before, 15% now, as the text says. Levels 2-5 have the same value in both rows.
    (
        "demona-passive-chance-row",
        't.mKt=t.M8t.gKt',
        't.mKt=t.M8t.qKt',
        "the wrong row was read, so level 1 had the bonus too",
    ),
    # Donald Duck
    # Ol.$wt assigned row {9} over row {8}. Measured at level 5 with Daisy: 15% of max Health before, 22% (7% + 15%)
    # now. Without her 7% as before.
    (
        "donald-duck-daisy-extra-heal",
        '(this.ilt()&&(t=this.rut.rlt*this.Zr().z)',
        '(this.ilt()&&(t+=this.rut.rlt*this.Zr().z)',
        "Daisy's additional heal replaced Donald's own instead of being added.",
    ),
    # Dopey
    # Cy.Du, Dopey's passive B: Du answers in damage points, the share was never multiplied by the damage t. Hit of
    # 10155 with 7 effects: 10154.5 before, 5179 (-49%) now; 9 effects the same; none 10155.
    (
        "dopey-damage-reduction",
        'return-(ln.u6(0,i,r.Drt.TUn)*r.Drt.OUn)',
        'return-(t*ln.u6(0,i,r.Drt.TUn)*r.Drt.OUn)',
        "The damage reduction was less than one point instead of a percentage.",
    ),
    # Dr Facilier
    # UR.Q_i set the damage without vn(), the mark for unavoidable damage. Measured on a target that evades: 0 damage
    # before, a full hit now. The ordinary card is evaded as before.
    (
        "dr-facilier-skull-card-unavoidable",
        's.Ac(this.g$.upi)',
        's.Ac(this.g$.upi).vn()',
        "The damage of the Skull Card could be evaded although it is unavoidable.",
    ),
    # OR.Tu must return the EXTRA damage but returned t*(1+share). Measured: 210% of the normal damage before, 122%
    # now at level 5 (with the two row fixes below). Clean target or no Downtown Villain: 100%.
    (
        "dr-facilier-leader-extra-damage",
        'return t*(1+this.ZL)',
        'return t*this.ZL',
        "The leader ability more than doubled the damage against harmed opponents.",
    ),
    # TR.z6 passed the literal .1 to OR; the row O6t.oTr was never read. Measured with the fix of OR.Tu: 122% at level
    # 5, which is the row.
    (
        "dr-facilier-leader-row",
        'i.ui(this.Z6,new OR(999999999,this.z2t,.1)',
        'i.ui(this.Z6,new OR(999999999,this.z2t,O6t.oTr(this.Z6.G5(this.Z6.EL),this.Z6))',
        "The leader bonus used a fixed 10% instead of its row {1} (14-22%).",
    ),
    # TR.O0 passed the literal .1 as well. Measured for a Villain added later: 210% before, 122% now.
    (
        "dr-facilier-leader-row-joining",
        't.ui(this.Z6,new OR(999999999,this.z2t,.1)',
        't.ui(this.Z6,new OR(999999999,this.z2t,O6t.oTr(this.Z6.G5(this.Z6.EL),this.Z6))',
        "The same fixed 10% for Villains who join the battle later.",
    ),
    # Edna Mode
    # Edna Mode, special A (lV): the crit was given whenever the target had a Harmful effect, also when it is no
    # Downtown Hero and nothing is flipped. The Downtown Hero test is now part of the condition. Target of another
    # category: crit before, none after. Downtown Hero with Harmful effects: crit in both. Without: none in both.
    (
        "edna-suit-crit-only-flipped",
        '(e=!1,e=0<a.r2(',
        '(e=!1,e=a.O2(X.FX)&&0<a.r2(',
        "Assistants crit although nothing was flipped.",
    ),
    # Edna Mode, special B (xV): the flip and the crit behind it waited for a flag that stays false. The test is now
    # whether the opponent has a Helpful effect. Roll won, 2 Helpful effects each: 2 left and no crit before; 1 left
    # and both assistants crit after. Roll lost or no Helpful effects: nothing flipped, no crit.
    (
        "edna-guest-flip",
        's&&o.x2(h.g$.R5n)',
        '0<n.r2(function(t){return t.Qu()==Q.Wu}).length&&o.x2(h.g$.R5n)',
        "The flip depends on a flag that is never set, so it never happens.",
    ),
    # Edna Mode, special B (xV): the second search loop compared the number of Harmful effects. It now compares the
    # health share, like the loop for Defense teammates. Teammates at 90% and 40% (the lower one harmed): Protect went
    # to the 40% one before, to the 90% one after. With a Defense teammate unchanged.
    (
        "edna-guest-highest-health",
        'c[r].r2(function(t){return t.Qu()==Q.Ju}).length>a.r2(function(t){return t.Qu()==Q.Ju}).length&&(a=c[r])',
        'c[r].s2()>a.s2()&&(a=c[r])',
        "Without a Defense teammate it picks the one with most Harmful effects, not the highest Health.",
    ),
    # Eeyore
    # mb.Hu, Eeyore's Tail moving with a hit: when Eeyore takes it back he plays the animation but got no Taunt, which
    # the description lists among what the Tail gives him. Same Taunt as at turn start. After the hit that brings it
    # back: no Taunt before, Taunt for 1 turn after.
    (
        "eeyore-tail-back-taunt",
        't.source==this.Hgt&&(this.Hgt.Vn(zNt.Cgt,',
        't.source==this.Hgt&&(this.Hgt.ui(this.Hgt,new J(this.Bgt.Ugt)),this.Hgt.Vn(zNt.Cgt,',
        "Getting his tail back did not give Taunt, only the turn start did.",
    ),
    # mb.us, Eeyore's Tail on an opponent: us() must return a share of Offense, but this returned the share times the
    # unit's Offense, so Offense went to 0, and back to full at the next refresh. Offense with 1 and 2 or more Harmful
    # effects (the Tail counts): flipped between 0% and 100% with each stat refresh before, 85% and 70% (the cap of
    # 30%) after.
    (
        "eeyore-tail-offense-share",
        'r=ln.u6(r,0,i),-(n.Zr().as*r)',
        'r=ln.u6(r,0,i),-r',
        "The opponent with the tail flipped between no Offense and full Offense instead of losing 15 to 30%.",
    ),
    # Elizabeth Swann
    # Elizabeth Swann, basic (RA): to avoid repeating a repeat, the code asked whether the acting place is 0, but the
    # engine swaps in a random free place. The repeat now carries a mark and the mark is tested. 400 basics with the
    # roll always won: with a teammate on place 0, 0 repeats before and 400 after. With place 0 free, 400 in both, and
    # 58 repeats repeated again before, 0 after. Assists still never repeat. (Part 1 of 2.)
    (
        "elizabeth-swann-repeat-chance-1",
        'this.nn()==_.Un&&0==this.$t()&&u.x2(this.g$.Dht)',
        'this.nn()==_.Un&&!this.context.wu&&u.x2(this.g$.Dht)',
        "The repeat depends on the board place number, so it is lost when place 0 is taken.",
    ),
    # Elizabeth Swann, basic (RA): to avoid repeating a repeat, the code asked whether the acting place is 0, but the
    # engine swaps in a random free place. The repeat now carries a mark and the mark is tested. 400 basics with the
    # roll always won: with a teammate on place 0, 0 repeats before and 400 after. With place 0 free, 400 in both, and
    # 58 repeats repeated again before, 0 after. Assists still never repeat. (Part 2 of 2.)
    (
        "elizabeth-swann-repeat-chance-2",
        'this.vt.Z3(u,this.Nt(),i,-1)',
        'this.vt.Z3(u,this.Nt(),i,-1,_.Un,!0,this)',
        "The repeat depends on the board place number, so it is lost when place 0 is taken.",
    ),
    # Eve
    # CV.Uut never read its row kWr. Measured at level 1 with a failed roll: 0 opponents kept Stealth before, all 3
    # now. One roll per opponent, as the Vulnerable part does.
    (
        "eve-stealth-purge-chance",
        'e.e2(O_)&&(e.c2(function(t){return t instanceof O_})',
        'e.e2(O_)&&f.on().x2(f.g$.kWr)&&(e.c2(function(t){return t instanceof O_})',
        "Stealth was always purged; the chance was never rolled.",
    ),
    # Evil Queen
    # Evil Queen, passive C (classes Ab and YD, normal and Empowered): the opponent branch added the teammate row {1}
    # (AVt, 20%). The row for opponents {4} (Uqr, 25%) was stored and never read. Level 5, Princess opponent: chance
    # 70% before, 75% after. Teammates and other opponents stay at 50%. (Part 1 of 2.)
    (
        "evil-queen-princess-opponent-1",
        'n.ri(i,t))}),this.ii(1),!0}else{t=this.g$.TVt;if(r.O2(X.jF)&&(t+=this.g$.AVt)',
        'n.ri(i,t))}),this.ii(1),!0}else{t=this.g$.TVt;if(r.O2(X.jF)&&(t+=this.g$.Uqr)',
        "The extra chance against an opposing Princess uses the teammate row, so it is 20% instead of 25%.",
    ),
    # Evil Queen, passive C (classes Ab and YD, normal and Empowered): the opponent branch added the teammate row {1}
    # (AVt, 20%). The row for opponents {4} (Uqr, 25%) was stored and never read. Level 5, Princess opponent: chance
    # 70% before, 75% after. Teammates and other opponents stay at 50%. (Part 2 of 2.)
    (
        "evil-queen-princess-opponent-2",
        '&&n.ri(i,t)}),this.ii(1),!0}else{t=this.g$.TVt;if(r.O2(X.jF)&&(t+=this.g$.AVt)',
        '&&n.ri(i,t)}),this.ii(1),!0}else{t=this.g$.TVt;if(r.O2(X.jF)&&(t+=this.g$.Uqr)',
        "The extra chance against an opposing Princess uses the teammate row, so it is 20% instead of 25%.",
    ),
    # Evil Queen, passive C (ZD and Db): the gain has already been added when the hook runs, so removing the finished
    # effect took nothing back. The same amount is now taken away with a speed meter loss. Opponent at 20% gaining
    # 30%: stayed at 50% before, back to 20% after. A failed roll leaves 50%. The loss counts as a Harmful effect she
    # inflicted, so her own +10% for that triggers once more. (Part 1 of 2.)
    (
        "evil-queen-steal-speed-meter-1",
        'u.g0(),r.ui(n,new lFt(n.g$.Mut)))',
        'u.g0(),r.ui(n,new ST(u.$ot),!1),r.ui(n,new lFt(n.g$.Mut)))',
        "She copies the speed meter an opponent gained but the opponent keeps it.",
    ),
    # Evil Queen, passive C (ZD and Db): the gain has already been added when the hook runs, so removing the finished
    # effect took nothing back. The same amount is now taken away with a speed meter loss. Opponent at 20% gaining
    # 30%: stayed at 50% before, back to 20% after. A failed roll leaves 50%. The loss counts as a Harmful effect she
    # inflicted, so her own +10% for that triggers once more. (Part 2 of 2.)
    (
        "evil-queen-steal-speed-meter-2",
        'u.g0(),r.ui(n,new lFt(n.g$.Mut)),r.ui(n,new jw(n.g$.OVt)',
        'u.g0(),r.ui(n,new ST(u.$ot),!1),r.ui(n,new lFt(n.g$.Mut)),r.ui(n,new jw(n.g$.OVt)',
        "She copies the speed meter an opponent gained but the opponent keeps it.",
    ),
    # Gadget
    # iR. The second loop tested harmful instead of helpful effects and its result was never used. Measured with
    # helpful effects on every opponent: 11 CHARGED before, 6 now; with none 12 as before.
    (
        "gadget-charged-only-without-helpful",
        'U=0,H=i;U<H.length;U++){_=H[U];if(0<N.nki(_)){C=!1;break}}for(',
        'U=0,H=(C=!0,i);U<H.length;U++){_=H[U];if(0<N.$Mi(_)){C=!1;break}}if(C)for(',
        "the condition tested harmful effects and its result was not used",
    ),
    # $j.T0. It gave Magic instead of CHARGED, and for any teammate instead of Rescue Rangers only. Measured: harm on
    # a ranger gave +1 Magic, now 1 CHARGED; harm on another teammate gave Magic, now nothing.
    (
        "gadget-charged-for-ranger-harm",
        '{this.Nt(this.u$)&&t.lt()==this.lt()&&n.Qu()==Q.Ju&&Math.random()<this.rut.jMi&&(t=new kFt(!1,this.rut.RMi,!0),this.ui(this,t,!1))}',
        '{if(this.Nt(this.u$)&&t.lt()==this.lt()&&t.O2(X.bY)&&n.Qu()==Q.Ju&&Math.random()<this.rut.jMi)for(t=0;t<this.rut.RMi;t++)this.ui(this,new it(!0),!1)}',
        "Magic was given instead of CHARGED, and for every teammate",
    ),
    # $j.g5. The chance was the constant 1 and the row was never read. Measured with a roll of 0.7: row 50% reflected
    # before, now not; row 100% (levels 3-5) as before.
    (
        "gadget-reflect-chance",
        't.Qu()==Q.Ju&&Math.random()<1&&(this.AMi.push(t)',
        't.Qu()==Q.Ju&&Math.random()<this.Drt.QZr&&(this.AMi.push(t)',
        "the chance row was never read",
    ),
    # Gaston
    # kE, Gaston's passive: the stats read max health from os(); gLt() had no caller. 2 Kingdom characters: 40732
    # before, 47250 (+16%) now.
    (
        "gaston-max-health",
        't.prototype.gLt=',
        't.prototype.os=',
        "The max Health bonus sat in a method nothing calls.",
    ),
    # ME.m5, Gaston's passive: the filter knew the Villain tag only. Won roll: The Beast (Kingdom) no Defense Up
    # before, 1 now; Ursula (Villain) as before.
    (
        "gaston-kingdom-defense-up",
        '||!t.O2(X.W3))});i<r.length;i++){var u,s=r[i];this.x2(this.ELt)',
        '||!t.O2(X.W3)&&!t.O2(X.AQ))});i<r.length;i++){var u,s=r[i];this.x2(this.ELt)',
        "Kingdom teammates never had the chance for Defense Up, only Villains.",
    ),
    # SE (The Most Magnificent Shot): two Kc calls on one hit, only the last effect survives. Both effects now go into
    # one call. Measured on the main target at level 5: Offense Down 1 and Blind 0 before, both 1 now; level 3 (no
    # Offense Down): Blind as before. Adjacent opponents: their Offense Down row is 0 up to level 5, so nothing is
    # lost there.
    (
        "gaston-blind-and-offense-down",
        '0<f.nNt&&(r=new Uw(f.nNt),n.Kc(f.on(),r))',
        '0<f.nNt&&n.Kc(f.on(),r,new Uw(f.nNt))',
        "Kc replaces the effects of a hit, so Offense Down pushed out the Blind.",
    ),
    # Genie Jafar
    # ORt.us and ORt.xs returned the bare rows; the stacks of this effect are its turns, Lu(). Measured with 5% and 3%
    # per stack: 3 stacks -5% and -3% before, -15% and -9% after; 1 stack -5% and -3% both.
    (
        "genie-jafar-ablaze-per-stack",
        't.prototype.us=function(){return-this.WL},t.prototype.xs=function(){return-this.d2t}',
        't.prototype.us=function(){return-this.WL*this.Lu()},t.prototype.xs=function(){return-this.d2t*this.Lu()}',
        "Ablaze reduced Offense and Speed by one stack whatever its number of stacks.",
    ),
    # g_.Tt tested the target instead of Genie Jafar. Measured: own health 10%: 4879 before, 6098 after; target at 10%
    # and himself full: 6098 before, 4879 after; both full 4879 both.
    (
        "genie-jafar-own-health",
        '(e.s2()<this.g$.jXt',
        '(o.s2()<this.g$.jXt',
        "The low health bonus looked at the target's health.",
    ),
    # U_ had the hook for outgoing damage (Tu) instead of the one for incoming damage (Du). Measured at 20% on 10000:
    # takes 10000 and deals 12000 before; takes 12000 and deals 10000 after.
    (
        "genie-jafar-summons-take-more",
        'U_=function(r){function t(t,n,i){i=r.call(this,0,i=void 0===i?!0:i)||this;return i.nYt=t,i.d2t=n,i.k0(E.mh),i}return I(t,r),t.prototype.Tu=function(t,n,i)',
        'U_=function(r){function t(t,n,i){i=r.call(this,0,i=void 0===i?!0:i)||this;return i.nYt=t,i.d2t=n,i.k0(E.mh),i}return I(t,r),t.prototype.Du=function(t,n)',
        "The mark on summoned opponents raised the damage they deal, not the damage they take.",
    ),
    # The row jXt was read nowhere; Hu now sets the flag that the roll in q0 and T0 sets. It is cleared at each turn
    # start as before. Measured with a failing roll: hit for 40% of max health: no Stun before, Stun after; hit for
    # 10%, and the next turn: no Stun both.
    (
        "genie-jafar-heavy-hit-stun",
        'var n;t.r5&&t.gk>this.BXt.Ent',
        'var n;0<this.Drt.jXt&&t.r5&&t.source&&t.source.lt()!=this.lt()&&t.gk>this.Drt.jXt*this.Zr().z&&(this.UXt=!0),t.r5&&t.gk>this.BXt.Ent',
        "The Stun guaranteed by a hit above 30% of his health was never switched on.",
    ),
    # pG.Tt tested the target instead of Genie Jafar. Measured with the raid move: own health 10%: 2853 before, 3566
    # after; target at 10% and himself full: 3566 before, 2853 after; both full 2853 both.
    (
        "genie-jafar-raid-own-health",
        '(e.s2()<this.g$.c9i',
        '(o.s2()<this.g$.c9i',
        "The low health bonus of the raid Genie Jafar looked at the target's health, like the playable one.",
    ),
    # Gizmoduck
    # nV.Tt gives the Shield before the shot arrives, and the Shield was tested on arrival. This part remembers at the
    # start whether he has one; the next fix uses it. Measured without a Shield: 80% before, 50% now; with one 80%.
    (
        "gizmoduck-shield-at-start",
        'this.ptt(this.int),this.Zn(0,this.d4n)',
        'this.q4n=this.on().e2(w2),this.ptt(this.int),this.Zn(0,this.d4n)',
        "The bonus chance for having a Shield always applied, because the ability gives its own Shield before the hit arrives.",
    ),
    # nV.ptt tested the Shield when the shot arrived; it now uses the state remembered at the start (q4n). Without the
    # other half the bonus would never apply.
    (
        "gizmoduck-shield-at-start-check",
        'u.on().e2(w2)&&0<u.s4n',
        'u.q4n&&0<u.s4n',
        "Second half of gizmoduck-shield-at-start; the two belong together.",
    ),
    # Yg read the row j9n with G5(u$); the two other leader rows use G5(EL). Measured with passive 5 and leader 1: 6%
    # before, 2% now; passive 1 and leader 5: 2% before, 6% now. Equal levels unchanged.
    (
        "gizmoduck-leader-level",
        't.P9n=fvt.j9n(t.G5(t.u$),t)',
        't.P9n=fvt.j9n(t.G5(t.EL),t)',
        "The Crit Chance for teammates who are not Tech was read at the level of the passive, not of the leader ability.",
    ),
    # $g (I Am Gizmoduck): the place of the picked teammate was taken from the list of the chosen ones (i) and used on
    # the list of candidates (u). Measured at level 5 (2 random Tech teammates): with Gadget and Baymax one of them
    # got both gifts (0 and 2) for half of the rolls; with Gadget as the only Tech teammate and another one adjacent
    # she got 2. Now one gift for each Tech teammate. The same slip for the adjacent teammates has no effect, because
    # that row is 1 at every level.
    (
        "gizmoduck-tech-teammates-splice",
        'u.splice(i.indexOf(s),1)',
        'u.splice(u.indexOf(s),1)',
        "The picked Tech teammate was looked up in the wrong list, so the same teammate could get the Magic of both gifts and another one none.",
    ),
    # Go Go Tomago
    # Ex.mMt. Row {4} (fewer than 5 CHARGED) was never read: with 5 she still took one from the opponent and lost it.
    # Measured with 5: opponent 2 -> 1 before, stays 2 now; with 0 or 4 unchanged.
    (
        "go-go-steals-below-five",
        't.e2(it)&&i.x2(r.snt.NMt+n)&&(',
        't.e2(it)&&i.r2(function(t){return t instanceof it}).length<r.snt.uut&&i.x2(r.snt.NMt+n)&&(',
        "the row with the limit was never read",
    ),
    # Sx counted every teammate, not only Big Hero 6. Measured with one such teammate of two: speed meter +10% before,
    # +5% now; with none +10% before, 0 now.
    (
        "go-go-speed-per-big-hero",
        'r=this.vt.ud(s,!1,!0).length,(0<n||0<r)',
        'r=this.vt.ud(s,!1,!0).filter(function(t){return t.O2(X.VY)}).length,(0<n||0<r)',
        "every teammate was counted",
    ),
    # Goliath
    # FF.ihn. The Defense Down roll ran for every unit hit, though only the target is meant. Measured with a winning
    # roll: 1,1,1 before, 0,1,0 now.
    (
        "goliath-defense-down-on-target",
        'i.un(t,n).r5&&i.on().x2(i.snt.Eyi)',
        'i.un(t,n).r5&&t==i.On()&&i.on().x2(i.snt.Eyi)',
        "the effect was given to every unit hit",
    ),
    # RF.H0 gave the Magic to the hurt teammate's ability in that slot and not to Goliath. Measured: Goliath 0,
    # teammate +1 before; Goliath +1, teammate 0 now.
    (
        "goliath-magic-for-himself",
        '(t.N2(this.IL,this.Mtt.r4t),t.Vn(G.Jg,t,this.Mtt.r4t),this.ui(this,new VFt,!1))',
        '(this.N2(this.IL,this.Mtt.r4t),this.Vn(G.Jg,this,this.Mtt.r4t),this.ui(this,new VFt,!1))',
        "the Magic went to the hurt teammate",
    ),
    # WF and qF. The row for the additional defense with DEFENSE UP (10%) was never read. Measured defense with
    # DEFENSE UP: Goliath x1.750 -> x1.875, Darkwing Duck x1.80 -> x1.95; without DEFENSE UP and for others equal.
    # Three snippets that belong together.
    (
        "goliath-leader-defense-up-row",
        'n.Ayi(t)});t<i.length;t++)i[t].ui(this.Z6,new qF(this.snt.Dyi),!1)',
        'n.Ayi(t)});t<i.length;t++)i[t].ui(this.Z6,new qF(this.snt.Dyi,this.snt.lyi),!1)',
        "the row for DEFENSE UP was never read",
    ),
    # WF and qF. The row for the additional defense with DEFENSE UP (10%) was never read. Measured defense with
    # DEFENSE UP: Goliath x1.750 -> x1.875, Darkwing Duck x1.80 -> x1.95; without DEFENSE UP and for others equal.
    # Three snippets that belong together.
    (
        "goliath-leader-defense-up-later-units",
        'this.Ayi(t)&&t.ui(this.Z6,new qF(this.snt.Dyi),!1)',
        'this.Ayi(t)&&t.ui(this.Z6,new qF(this.snt.Dyi,this.snt.lyi),!1)',
        "the row for DEFENSE UP was never read",
    ),
    # WF and qF. The row for the additional defense with DEFENSE UP (10%) was never read. Measured defense with
    # DEFENSE UP: Goliath x1.750 -> x1.875, Darkwing Duck x1.80 -> x1.95; without DEFENSE UP and for others equal.
    # Three snippets that belong together.
    (
        "goliath-leader-defense-up-bonus",
        'function t(t){var n=i.call(this,0,E.mh)||this;return n.Oyi=t,n}return I(t,i),t.prototype.ss=function(){return this.Oyi}',
        'function t(t,r){var n=i.call(this,0,E.mh)||this;return n.Oyi=t,n.lyi=r||0,n}return I(t,i),t.prototype.ss=function(){var t=this.o0();return this.Oyi+(t&&t.e2(N)?this.lyi:0)}',
        "the row for DEFENSE UP was never read",
    ),
    # Goofy
    # Class jD.H0: the test for three Counters stood outside the branch that gains one. Measured with six big hits:
    # Evasion 0,0,1,2,3,4 before, now 0,0,1,1,1,1. After a Counter is used, gaining the third again gives Evasion
    # again; small hits give nothing.
    (
        "goofy-evasion-third-counter",
        'this.Vn(PD.qnt,this,1)),this.shi())&&this.hhi()',
        'this.Vn(PD.qnt,this,1),this.shi()&&this.hhi()))',
        "Evasion was given at every trigger while three Counters were held, and not only on gaining the third.",
    ),
    # Grumpy
    # AF.Tt did t+=min(.7,.1*count) on a damage of thousands. Measured with 0/1/3/7/9 Harmful effects: 100% always
    # before; 100/110/130/170/170% now.
    (
        "grumpy-bonus-damage",
        't+=v<n?v:n',
        't*=1+(v<n?v:n)',
        "The bonus damage per Harmful effect was added as less than one point instead of a percentage.",
    ),
    # Hades
    # aI.Pmn read Gdt.Fmn (.25/.3) instead of the never read Gdt.jeu (.375/.5). Measured per tick: level 4 .25 x
    # offense, now .375; level 5 .3, now .5; none at level 1 as before.
    (
        "hades-fireball-continuous-damage",
        'this.Pmn(v,o,d),n,r)}return this.ii(b),!0}return!1},n.prototype.Pmn=function(t,n,i){var r=Gdt.jmn(this.Nt().cv,this.on()),u=(Gdt.Rmn(this.Nt().cv,this.on()),Gdt.Fmn(',
        'this.Pmn(v,o,d),n,r)}return this.ii(b),!0}return!1},n.prototype.Pmn=function(t,n,i){var r=Gdt.jmn(this.Nt().cv,this.on()),u=(Gdt.Rmn(this.Nt().cv,this.on()),Gdt.jeu(',
        "The Continuous Damage of Fireball used another, lower row than the one of the description.",
    ),
    # nq.Pmn is a copy of aI.Pmn and read Gdt.Fmn (.25/.3) instead of Gdt.jeu (.375/.5). Measured per tick with the
    # class put in his basic slot: level 4 .25 x offense, now .375; level 5 .3, now .5; none at level 1 as before.
    (
        "hades-boss-fireball-continuous-damage",
        'this.Pmn(x,a,b),h,e)}return this.ii(_),!0}return!1},n.prototype.Pmn=function(t,n,i){var r=Gdt.jmn(this.Nt().cv,this.on()),u=(Gdt.Rmn(this.Nt().cv,this.on()),Gdt.Fmn(',
        'this.Pmn(x,a,b),h,e)}return this.ii(_),!0}return!1},n.prototype.Pmn=function(t,n,i){var r=Gdt.jmn(this.Nt().cv,this.on()),u=(Gdt.Rmn(this.Nt().cv,this.on()),Gdt.jeu(',
        "The boss copy of Fireball has the same wrong row for its Continuous Damage.",
    ),
    # Happy
    # ZC.T0 asked for `n instanceof $` and `n.Qu()==Q.Wu` together. Now Defense Down goes to passive A and Helpful
    # effects to passive B; his own effects do not count. Measured with the roll won (30% at level 5): nothing before,
    # now he has a copy of the Offense Up and +15% Speed Meter; once a turn, not for opponents, passive A unchanged.
    (
        "happy-something-is-cooking-1",
        'n instanceof $&&((i=this.Nt(this.u$))?(this.l2t',
        '(n instanceof $&&(i=this.Nt(this.u$))?(this.l2t',
        "The passive could never start: its test sat behind the test for Defense Down, which is not a Helpful effect.",
    ),
    # ZC.T0 asked for `n instanceof $` and `n.Qu()==Q.Wu` together. Now Defense Down goes to passive A and Helpful
    # effects to passive B; his own effects do not count. Measured with the roll won (30% at level 5): nothing before,
    # now he has a copy of the Offense Up and +15% Speed Meter; once a turn, not for opponents, passive A unchanged.
    (
        "happy-something-is-cooking-2",
        ':t.Kr()&&n.Qu()==Q.Wu&&(i=this.Nt(this.tit))&&!this.x2t',
        ':t!=this&&t.Kr()&&n.Qu()==Q.Wu&&(i=this.Nt(this.tit))&&!this.x2t',
        "The passive could never start: its test sat behind the test for Defense Down, which is not a Helpful effect.",
    ),
    # Hercules
    # Unit HV.C5 lowered the damage before the hit and the status AV (Du) lowered it again. C5 also subtracted Defense
    # from hits that ignore it. The cut in C5 is removed. Measured at a row of 40% with Taunt: 36% of the damage
    # arrived (30% for hits that ignore Defense), now 60% in both cases. Without Taunt and Protect nothing changes.
    (
        "hercules-reduction-once",
        ')},t.prototype.C5=function(t){var n;this.Nt(this.tit)&&(this.e2(VFt)||this.e2(J))&&0<this.Drt.kdn&&(n=(n=t.gk-this.Zr().ap)-n*this.Drt.kdn,t.gk=n,t.lc=!1)',
        ')},t.prototype.C5=function(t){',
        "The damage reduction with Taunt was applied twice.",
    ),
    # Hermes
    # Class zl.oht(true) is the follow-up attack under Haste; it used Ent (row of the three hits) and wlt was never
    # read. Measured at level 5: follow-up 0.667 x offense before, 0.333 now; the three normal hits stay 0.667.
    # Defense is split as before.
    (
        "hermes-follow-up-damage-row",
        'var i=(this.g$.Ent*this.g$.Hot-n.Zr().ap)/this.g$.Hot,i=new U(i).Rc(1).Dc(W.Gu),i=this.un(n,i)',
        'var i=((t?this.g$.wlt:this.g$.Ent)*this.g$.Hot-n.Zr().ap)/this.g$.Hot,i=new U(i).Rc(1).Dc(W.Gu),i=this.un(n,i)',
        "The follow-up attack used the damage row of the three normal hits; its own row was never used.",
    ),
    # Class Gl (only used here) copied the sign of the Defense penalty FE; its value is added to the crit chance.
    # Measured at 41%: hits at 36, 31, 26, 21% before, now 46, 51, 56, 61%.
    (
        "hermes-hit-raises-crit-chance",
        't.Z6=i,t.gk=-1*r',
        't.Z6=i,t.gk=r',
        "Each hit lowered this character's Critical Chance instead of raising it.",
    ),
    # Class Jl.vxt: indexOf(e,1) and splice without a count (a misplaced bracket) removed the picked effect and all
    # behind it, or the wrong end of the list. Measured with the count row 2: one effect when the first of the list
    # was picked, now always two different ones.
    (
        "hermes-random-effects-splice",
        'o.splice(o.indexOf(e,1))',
        'o.splice(o.indexOf(e),1)',
        "After the first random Helpful effect all effects behind it in the list were thrown away too, so the second one was often missing.",
    ),
    # Huntsman
    # xM. The comparison put adjacent teammates last. Measured with one Kingdom Villain adjacent: he was called last
    # in 20 of 20, now first in 20 of 20.
    (
        "huntsman-prefers-adjacent",
        's=s.sort(function(t){return t.qn(f)?1:-1})',
        's=s.sort(function(t,n){return(n.qn(f)?1:0)-(t.qn(f)?1:0)})',
        "the sort order was reversed",
    ),
    # bM. The roll for adjacent teammates also ran for the target itself, on top of its own sure assist. Measured:
    # target attacked twice before, once now; its neighbours unchanged.
    (
        "huntsman-assist-roll-for-adjacent",
        'h.x2(s.g$.zUt)&&u.U2(s.context,n)}s.ri(o,new O_(',
        'u!=o&&h.x2(s.g$.zUt)&&u.U2(s.context,n)}s.ri(o,new O_(',
        "the target took part in the roll for adjacent teammates",
    ),
    # Ian
    # Only Boombastia (Ld) and Voltar Thundasir (Qd) rolled t3t after their hit; Nd did not. Measured with the roll
    # won: Offense Down of 2 turns became 3 (the extension of the ability itself) before, 4 now. Roll lost: 3. The
    # other two moves are unchanged.
    (
        "ian-magnora-gantuan-passive",
        '_.un(t,n),t.Vn(mWt.pR',
        '_.un(t,n).r5&&_.on()instanceof Rd&&_.on().x2(_.on().t3t)&&0<(n=t.r2(function(t){return t.Qu()==Q.Ju})).length&&n[tt.Mx(n.length)].V0(_.on().i3t),t.Vn(mWt.pR',
        "Magnora Gantuan deals damage but never rolled the passive that extends a Harmful effect.",
    ),
    # Jack Jack
    # WB.wKn, the draw of Jack-Jack's form: the bonus per 'The Incredibles' Hero teammate widened only the Metal
    # range; the description promises it for Metal and Electric. Two such teammates: Metal 37.5%, Electric 20.8%
    # before, 32% each after; none: 25% each, unchanged.
    (
        "jack-jack-electric-share",
        't=r+this.nKn+this.sKn*t,u=t+this.rKn',
        's=this.sKn*t,t=r+this.nKn+s,u=t+this.rKn+s',
        "Incredibles teammates raised the chance of Metal Jack-Jack only, not of Electric Jack-Jack.",
    ),
    # Jack Skellington
    # Tw.T0 compared the teams with == . Measured: three opponents with Fear gave no Shield and a teammate with Fear
    # 3%; now 3% / 6% / 9% and nothing for the teammate.
    (
        "jack-skellington-pumpkin-shield-fear",
        'i.lt()==t.lt()&&n instanceof yw&&(t=this.a4t',
        'i.lt()!=t.lt()&&n instanceof yw&&(t=this.a4t',
        "The Pumpkin Shield watched its owner's own team for Fear instead of the opponents.",
    ),
    # Jangles The Clown
    # Jangles' special A, three balloons of a colour: Silence read the row of Sleep and Sleep that of Silence. Silence
    # 1 turn and Sleep 2 before, 2 and 1 after, as the description has them.
    (
        "jangles-silence-turns",
        't.U9t=Bbt.gvi(',
        't.U9t=Bbt.Cvi(',
        "The turns of Silence and Sleep were swapped.",
    ),
    # The other half of jangles-silence-turns.
    (
        "jangles-sleep-turns",
        't.Vvi=Bbt.Cvi(',
        't.Vvi=Bbt.gvi(',
        "The turns of Silence and Sleep were swapped.",
    ),
    # HP.ptt, Jangles' special B: counted every Villain. Now counted as the Shield of the same ability does (Downtown
    # Villains, himself included). With Scar and Jafar beside him 30% before, 10% after; three Downtown Villains still
    # 30%.
    (
        "jangles-crit-per-downtown-villain",
        'i=r.vt.El(r.on(),X.W3,!0,!0),n=u.r2(',
        'i=r.vt.Rn(function(t){return t.mt(r.on())&&t.O2(X.W3)&&t.O2(X.nq)}).length,n=u.r2(',
        "Villains of any origin raised his crit chance, not only Downtown ones.",
    ),
    # Jasmine
    # AS.Tt sorted upwards and took the first. Measured with opponents at 90%, 50% and 20%: hits the 20% one before,
    # the 90% one after; a named attacker is hit both.
    (
        "jasmine-rajah-highest-health",
        'c=this.On();return c||0<(t=this.vt.$r(f).sort(function(t,n){return t.s2()-n.s2()})',
        'c=this.On();return c||0<(t=this.vt.$r(f).sort(function(t,n){return n.s2()-t.s2()})',
        "The counter for Rajah picked the opponent with the lowest health.",
    ),
    # Kida
    # cF, Kida's basic attack without Empowered: the Speed Meter row iF.cmi was read only by the Empowered version.
    # `o` gives it once per use, on the first of the three hits that crits. Measured with a crit: 0 before, 20% after;
    # without a crit none, as before. The hits call `o` through kida-basic-crit-hits.
    (
        "kida-basic-crit-speed-meter",
        'iF.V$(this),r=i.Ent,i=i.emi,u=this.On()',
        'iF.V$(this),s=i.cmi,h=!1,o=function(t){t.t5&&0<s&&!h&&(h=!0,n.ri(n.on(),new st(s)))},r=i.Ent,i=i.emi,u=this.On()',
        "Her normal basic attack promised Speed Meter on a critical strike but never gave it.",
    ),
    # cF, the three hits of Kida's basic attack: hand each hit's result to `o` from kida-basic-crit-speed- meter; the
    # two edits only work together.
    (
        "kida-basic-crit-hits",
        'this.Zn(.25,function(){u&&(n.un(u,t),n.on().Vn(KWt._W,u,0))}),this.Zn(.75,function(){u&&(n.un(u,t),n.on().Vn(KWt._W,u,0))}),this.Zn(.35,function(){u&&(n.un(u,t),n.on().Vn(KWt._W,u,0))})',
        'this.Zn(.25,function(){u&&(o(n.un(u,t)),n.on().Vn(KWt._W,u,0))}),this.Zn(.75,function(){u&&(o(n.un(u,t)),n.on().Vn(KWt._W,u,0))}),this.Zn(.35,function(){u&&(o(n.un(u,t)),n.on().Vn(KWt._W,u,0))})',
        "The three hits of her basic attack report their crit to the fix above.",
    ),
    # wF, Kida's special B: the cleanse that prefers Heal Block and Helpful Immunity ran last, after those two had
    # blocked the heal, Shield, Defense Up and Continuous Healing of the same ability. Same block, moved to the front
    # as the description orders it; X2 refreshes the unit so the heal sees it. On a teammate with both: heal 0 and no
    # Defense Up or Continuous Healing before; heal 7311, both applied after. A teammate without them: unchanged.
    (
        "kida-special-cleanse-first",
        'if(i.Mn(c,r),0<u&&i.ri(c,new w2(u)),0<s&&i.ri(c,new N(s)),0<o)for(var t=0;t<h;t++)i.ri(c,new Om(e,o));var n;0<f&&(n=f,n-=c.c2(function(t){return t instanceof QC||t instanceof pFt}),c.a2(Q.Ju,n))}',
        'var n;if(0<f&&(n=f,n-=c.c2(function(t){return t instanceof QC||t instanceof pFt}),c.a2(Q.Ju,n),c.X2()),i.Mn(c,r),0<u&&i.ri(c,new w2(u)),0<s&&i.ri(c,new N(s)),0<o)for(var t=0;t<h;t++)i.ri(c,new Om(e,o))}',
        "The cleanse came after the heal and shield, so Heal Block and Helpful Immunity had already stopped them.",
    ),
    # xF, Kida's passive A without Empowered: healed the target first and cleansed Heal Block afterwards. Swapped, as
    # the description orders it; X2 refreshes the unit so the heal sees it. On a teammate with Heal Block: heal 0
    # before, 8726 after (8726 without Heal Block, unchanged).
    (
        "kida-passive-cleanse-first",
        'var t;s.Mn(e,h),0<o&&(t=o,t-=e.c2(function(t){return t instanceof QC||t instanceof pFt}),e.a2(Q.Ju,t));for(',
        'var t;0<o&&(t=o,t-=e.c2(function(t){return t instanceof QC||t instanceof pFt}),e.a2(Q.Ju,t),e.X2()),s.Mn(e,h);for(',
        "The passive healed before it cleansed Heal Block, so the heal was lost.",
    ),
    # EF, the Invulnerable Kida gains when she becomes Empowered: it shows the Invulnerable icon but only had Rs (stay
    # at 1 Health). Added the two hooks A6, the ordinary Invulnerable, has: no damage (Xs) and no Harmful effects
    # (n0). It still ends with the current turn. A hit worth half her Health took 50% before and 0% after; without the
    # effect it still takes 50%.
    (
        "kida-invulnerable",
        'n.prototype.Rs=function(){return!0},n.prototype.Qu=function(){return Q.r0},n.prototype.rs=function(){return S.Oo},n}(M)',
        'n.prototype.Rs=function(){return!0},n.prototype.Xs=function(){return!0},n.prototype.n0=function(t){return t.Qu()==Q.Ju},n.prototype.Qu=function(){return Q.r0},n.prototype.rs=function(){return S.Oo},n}(M)',
        "Her Invulnerable only kept her from being defeated; damage and Harmful effects still landed.",
    ),
    # The unit is refreshed after the cleanse, as in kida's other heals. Measured on a teammate with Heal Block at
    # level 5: heal 0 before, 8726 after; level 1 has no cleanse.
    (
        "kida-empowered-passive-heal",
        'i.a2(Q.Ju,n)),a.Mn(i,u)}})}(x[c])',
        'i.a2(Q.Ju,n),i.X2()),a.Mn(i,u)}})}(x[c])',
        "Her Empowered passive cleanses first, but the heal still saw the removed Heal Block.",
    ),
    # King Candy
    # Class eV.ptt: the counter U4n is already 2 at the second hit. Measured at a row of 35%: hits 1 / 1.7 / 2.05
    # before, now 1 / 1.35 / 1.7.
    (
        "king-candy-subsequent-hit-bonus",
        '(this.U4n*this.g$.FOt)',
        '((this.U4n-1)*this.g$.FOt)',
        "The first hit was counted as a subsequent one, so the second hit already had the bonus twice.",
    ),
    # King Triton
    # RE, King Triton's special A: jn() filters with the default rules, in which Taunt binds. Same random pick, with
    # Ht.Nn set (Taunt ignored); Stealth still protects. One opponent with Taunt: all 3 random hits on it before,
    # spread over all three now.
    (
        "king-triton-ignores-taunt",
        'var s=this.jn(n,t);if(0<s.length)for(var h=this,i=0;i<t;i++)',
        'var s=[],y=new Ht,o=(y.Nn=!0,this.vt.Rn(function(t){return n.lt()==t.lt()&&r.Fn(t,y)}));for(;s.length<t&&0<o.length;)s.push(o[Math.floor(Math.random()*o.length)]);if(0<s.length)for(var h=this,i=0;i<t;i++)',
        "The random hits that ignore Taunt could only pick taunting opponents.",
    ),
    # WE, King Triton's leader ability: $Wt is given INSTEAD of ZWt, although it is the additional part. It now holds
    # the sum. Raid, Mermaid teammates: +15% before, +35% (20% + 15%) now; others and outside raids +20% as before.
    (
        "king-triton-additional-offense",
        't.YWt=i,t.ZWt=r,t.$Wt=u',
        't.YWt=i,t.ZWt=r,t.$Wt=r+u',
        "In raids his Little Mermaid teammates got the smaller additional bonus instead of the normal one plus the additional one.",
    ),
    # Kronk
    # Kronk, special A (sU): with Fury the heal took the minimum row, never a value between the two rows. It now rolls
    # between minimum and maximum. Without Fury it stays at the maximum. With Fury at a middle roll: 1.50 x Recovery
    # before, 1.95 after (range 1.5-2.4).
    (
        "kronk-recipe-random-heal",
        'var n=o.NAn,i=o.zAn,r=o.JAn',
        'var n=tt.px(o.NAn,o.WAn),i=o.zAn,r=o.JAn',
        "The heal is always the minimum with Fury and always the maximum without, never in between.",
    ),
    # Kronk, special A (sU): each successful roll used a cleanse without a count, which removes everything. Each
    # success now removes one effect, and the number of rolls is fixed beforehand. 4 Harmful effects, 1 roll won: 0
    # left before, 3 after. 2 won: 2 left. 0 won: 4 left as before. Without Fury all are still cleansed.
    (
        "kronk-recipe-cleanse-each",
        'for(var h=0;h<e.r2(function(t){return t.Qu()==Q.Ju}).length;h++)o.on().x2(i)&&o.ri(e,new p8(F.yV,!0))',
        'for(var h=e.r2(function(t){return t.Qu()==Q.Ju}).length;0<h;h--)o.on().x2(i)&&o.ri(e,new p8(F.yV,!0,1))',
        "One lucky roll cleanses every Harmful effect instead of only that one.",
    ),
    # Kronk, special B (hU): stealing Helpful effects had no Fury check and followed the Blind roll alone. Without
    # Fury and with Blind landed: 3 effects stolen before, 0 after. With Fury 3 as before.
    (
        "kronk-guide-steal-only-fury",
        '0<f.MDn)&&e)',
        '0<f.MDn)&&f.iDn.UAn()&&e)',
        "The steal that needs Fury also happens without it.",
    ),
    # Kronk, passive A (oU): a list was tested as if it were yes or no, and the 30% was added as a bare number. With
    # Yzma each heal is now 30% bigger: 1.150 x Recovery before, 1.495 after. Without her 1.150 as before.
    (
        "kronk-workout-yzma-bonus",
        '.filter(function(t){return t instanceof WC})&&(t+=i.VDn)',
        '.filter(function(t){return t instanceof WC}).length&&(t*=1+i.VDn)',
        "The 30% Yzma bonus is added as 0.3 Health, with or without her.",
    ),
    # Kronk, passive B (tU): a list was tested as if it were yes or no, so Yzma always counted as present. The second
    # bonus is meant for when she is absent. Measured: 60% to gain and 60% to lose in every team before; with Yzma 60%
    # / 30%, without her 30% / 60% after.
    (
        "kronk-fury-yzma-chances",
        'filter(function(t){return t instanceof WC});this.UAn()?(n=n,u&&(n+=r)',
        'filter(function(t){return t instanceof WC}).length;this.UAn()?(n=n,u||(n+=r)',
        "Both Yzma bonuses always count, whether she is there or not.",
    ),
    # Kronk, passive B (tU): the Defense effect was only created when Fury is lost. He now has it from the start of
    # the battle; gaining Fury removes it as before. Defense at battle start 1181 before, 1417 after (+20%).
    (
        "kronk-start-defense",
        'this.vt.yh.Ih(A.j9,this)},t.prototype.H0=function(t,n){var i;t==this&&(t=this.Nt(this.qg))&&!t.Kt()&&this.q5(this.qg)&&(i=Math.max(this.rut.mAn',
        'this.vt.yh.Ih(A.j9,this),this.ui(this,new iU(this.Drt.DAn),!1)},t.prototype.H0=function(t,n){var i;t==this&&(t=this.Nt(this.qg))&&!t.Kt()&&this.q5(this.qg)&&(i=Math.max(this.rut.mAn',
        "The Defense bonus for having no Fury is missing until Fury was gained and lost once.",
    ),
    # Kuzco
    # t_.Tu must return only the extra damage, since the engine adds it to the hit. Used by no other character.
    # Measured on a 1000 hit: bonus 25% gave 2250 before, 1250 after; 45% gave 2450, now 1450; no bonus 1000 both.
    (
        "kuzco-guard-bonus",
        'return t*(1+this.ozt)',
        'return t*this.ozt',
        "The called guard dealt its whole damage a second time on top of the bonus.",
    ),
    # aR deals Tqt, which was filled from the Human row; the Llama row was never read. Measured at level 5: 4.5 x
    # offense before, 5.0 x after. The Human move reads its own row and is unchanged.
    (
        "kuzco-llama-boom-baby-row",
        't.Tqt=t.Mtt.Ent',
        't.Tqt=t.Mtt.Hqt',
        "The Llama Form special used the Human Form damage row.",
    ),
    # KE.k5: Kt is a method; without brackets !i.Kt is always false, so the bonus effect ZE was never given. Measured
    # with 9 Groove at level 5: Llama evasion 27% before, 42% after; Human crit chance 38% before, 74% after.
    (
        "kuzco-groove-bonus",
        'i&&!i.Kt&&',
        'i&&!i.Kt()&&',
        "The Groove bonuses were never applied because a call lacks its brackets.",
    ),
    # The row was copied to eqt and read nowhere. ZE now has the defense hook next to the evasion one. Measured in
    # Llama Form at 6% per Groove: defense 1482 before; 1838 with 4 Groove and 2282 with 9 after; Human Form 1482
    # both.
    (
        "kuzco-groove-defense",
        'n.prototype.ps=function(){return this.$qt&&',
        'n.prototype.ss=function(){return this.$qt&&this.$qt.e2(YE)?this.$qt.eqt*this.$qt.rqt:0},n.prototype.ps=function(){return this.$qt&&',
        "The Defense bonus per Groove was stored and never used.",
    ),
    # ZE.ls returned the bare row while crit chance beside it is multiplied by the Groove count. Measured in Human
    # Form with Guaranteed Crit and 9 Groove: crit power 1.90 originally, 1.94 with the bonus effect alone, 2.26 (+4%
    # x 9) after; without Guaranteed Crit 1.90.
    (
        "kuzco-groove-crit-power",
        'this.$qt.e2(D6)?this.$qt.vqt:0',
        'this.$qt.e2(D6)?this.$qt.vqt*this.$qt.rqt:0',
        "The Crit Damage bonus was given once instead of per Groove.",
    ),
    # KE.to alone updated rqt, so new Groove did not count until some other effect was removed. Measured after gaining
    # 4 and then 5 Groove: counted 0 and 0 before, 4 and 9 after.
    (
        "kuzco-groove-count",
        't instanceof XE&&this.Kqt()>=this.Iqt',
        't instanceof XE&&(this.rqt=this.Kqt())>=this.Iqt',
        "The Groove count behind the bonuses was only refreshed when an effect ended.",
    ),
    # ZE.P0 also asked for Llama Form, while the text lists the reward apart from both forms (and Human Form is the
    # one that profits). Measured: Human Form defeats an opponent +0 before, +1 after; a teammate does: +0 both.
    (
        "kuzco-defeat-crit-both-forms",
        'this.$qt&&this.$qt.e2(YE)&&n&&n.qt()==this.$qt',
        'this.$qt&&n&&n.qt()==this.$qt',
        "The Guaranteed Crit for a defeat was tied to Llama Form.",
    ),
    # KE.p5 gave only the base row; KE.Ou also adds the Pacha row. Measured on an Evade: with Pacha +1 before, +2
    # after; without him +1 both.
    (
        "kuzco-evade-pacha",
        'if(this.e2(YE))for(var i=0;i<this.Mqt;i++)',
        'if(this.e2(YE))for(var i=0,r=this.Mqt+(this.vt.ud(this,!1,!0).some(function(t){return t instanceof _C})?this.Eqt:0);i<r;i++)',
        "Pacha raised the Groove at turn start but not on an Evade.",
    ),
    # u_ was given only by the change into Llama Form. On Club Conquest offense he starts with 20 Groove and never
    # changes. Measured at level 5: precision 42% before, 82% after; a normal start is unchanged (42%).
    (
        "kuzco-human-precision-at-start",
        'this.Kqt()<this.Iqt&&this.Xqt()}',
        'this.Kqt()<this.Iqt?this.Xqt():t&&!t.Kt()&&this.ui(this,new u_(this.Drt.kzt),!1)}',
        "Starting in Human Form left out the Human Form Precision.",
    ),
    # KE: ZE is given in k5, which the engine calls only at battle start; a revived unit is a new one and gets D5
    # instead. With kuzco-groove-bonus alone, measured after a revival in Llama Form with 10 Groove: evasion 27% and
    # defense 1482, no ZE. With this: 43.6% and 2371. Needs the other kuzco-groove fixes.
    (
        "kuzco-groove-bonus-after-revival",
        'i.prototype.D5=function(t){t instanceof i&&t.Kqt()<this.Iqt&&',
        'i.prototype.D5=function(t){var n=this.Nt(this.u$);n&&!n.Kt()&&!this.e2(ZE)&&this.ui(this,new ZE,!1),t instanceof i&&t.Kqt()<this.Iqt&&',
        "A revived Kuzco had no Groove bonuses.",
    ),
    # Lily Houghton
    # VM.cQ, Lily's basic attack: a steal gives what it takes, as in every other ability that steals Speed Meter.
    # Target loses 20%: Lily +0% before, +20% now; lost roll: nothing moves.
    (
        "lily-basic-steals-speed-meter",
        '0<r.g$.sBt&&i.T2()&&t.Oc(1),r.un(i,t)',
        '0<r.g$.sBt&&i.T2()&&t.Oc(1),r.un(i,t).r5&&n&&r.ri(r.on(),new st(r.g$.FN,!0))',
        "The Speed Meter was taken from the target but never given to her.",
    ),
    # Linguini And Remy
    # PO.Tt tested 0<q7i before the Blind, and q7i is 0 at level 1. Measured at level 1 with the roll won or Remy
    # attached: no Blind, now Blind on the target only; from level 2 the adjacent opponents as before.
    (
        "linguini-blind-level-1",
        '0<h.g$.q7i&&(o.e2(OO)||o.x2(s)))for(var n=0,i=h.Wn(e,!0);',
        'o.e2(OO)||o.x2(s))for(var n=0,i=0<h.g$.q7i?h.Wn(e,!0):[e];',
        "The row for \"adjacent opponents too\" switched off the whole Blind at level 1.",
    ),
    # NO(team, owner, health, defense) got y7i (Defense) and U7i (Health) swapped. Measured at level 5: max Health
    # x1.15 and Defense x1.25, now x1.25 and x1.15. Levels 1-2 have .15 for both.
    (
        "linguini-leader-health-defense-swapped",
        'this.F0t.y7i,this.F0t.U7i)',
        'this.F0t.U7i,this.F0t.y7i)',
        "The leader ability handed over the Health and Defense rows in the wrong order.",
    ),
    # Mad Hatter
    # Pg. The rolled number 1-2 was used as the size of the chain, which counts the target itself, so there was always
    # exactly one more opponent. Now 1 or 2 more. Measured: always 1 chained; now 1 or 2 by the roll.
    (
        "mad-hatter-chain-one-or-two",
        'for(var r=tt.px(r,i),s=0,h=this.Kn(u,r,[1],!0)',
        'for(var r=Math.floor(tt.px(r,i+1))+1,s=0,h=this.Kn(u,r,[1],!0)',
        "the chain count included the target",
    ),
    # Pg.ptt. The bonus per helpful effect was added once, whatever he had. Measured chance at 0/1/3 helpful effects:
    # 40/40/40% before, 30/40/60% now.
    (
        "mad-hatter-purge-per-helpful",
        'h.on().x2(a)&&h.on().x2(e+f)',
        'h.on().x2(a)&&h.on().x2(e+f*h.on().r2(function(t){return t.Qu()==Q.Wu}).length)',
        "the bonus per helpful effect was not multiplied by their number",
    ),
    # Rg. The guarantee for the target was written into the shared roll, so the adjacent opponents always got the
    # effects too. Measured with a losing roll: 2,2,2 harmful effects before, 1,2,1 now; winning roll 2,2,2 as before.
    (
        "mad-hatter-guaranteed-on-target-only",
        'tt.I9(c),n=t[i]==l?!0:n)for(',
        'tt.I9(c),t[i]==l||n)for(',
        "the guarantee for the target carried over to the adjacent opponents",
    ),
    # Fg. The lower limit read row {0} (3) again and row {2} (4) was never used, so with exactly 3 harmful effects
    # nothing happened. Measured with 3: nothing before, now takes one from each teammate; 2 and 4 keep their side.
    (
        "mad-hatter-take-below-four",
        'e=n.D6n,f=(this.Zn(0,function(){h.on().Vn(lqt.T6n',
        'e=n.D6n,g=n.UCu,f=(this.Zn(0,function(){h.on().Vn(lqt.T6n',
        "the row with the lower limit was never read",
    ),
    # Fg. The lower limit read row {0} (3) again and row {2} (4) was never used, so with exactly 3 harmful effects
    # nothing happened. Measured with 3: nothing before, now takes one from each teammate; 2 and 4 keep their side.
    (
        "mad-hatter-take-below-four-check",
        'n=!0}else if(u.length<i){for(var i=this.vt.ud',
        'n=!0}else if(u.length<g){for(var i=this.vt.ud',
        "the row with the lower limit was never read",
    ),
    # Fg. The number taken from each teammate fell back to {1} instead of {3} (1), so up to 4 were taken. Measured:
    # teammates with 3 harmful effects kept 1 each before, now 2.
    (
        "mad-hatter-take-one-per-teammate",
        'i=n.length<e?n.length:o,r=0;r<i;r++){var u,s=n[r]',
        'i=n.length<e?n.length:e,r=0;r<i;r++){var u,s=n[0]',
        "the wrong row limited what is taken from each teammate",
    ),
    # Fg. The list was shortened while it was walked, so every second effect was skipped. Always the first of the rest
    # is taken now. Measured with 4 harmful effects and a row of 4: 2 moved before, 4 now.
    (
        "mad-hatter-gives-the-full-count",
        'var n,i,t=u[t];t&&((n=t.Ru(!1,!0))&&(i=c[',
        'var n,i,t=u[0];t&&((n=t.Ru(!1,!0))&&(i=c[',
        "the loop skipped every second effect",
    ),
    # Madam Mim
    # ty, Madam Mim's passive: ls() feeds Crit Power, Potency is Ms() (as in Gaston's EE). Row 10%: crit power +10%,
    # potency 0 before; potency +10%, crit power 0 now.
    (
        "madam-mim-potency",
        't.prototype.ls=function(){return this.oyn}',
        't.prototype.Ms=function(){return this.oyn}',
        "Her Potency bonus raised Crit Power instead.",
    ),
    # Maleficent
    # Maleficent, special B (kS): the 20% roll sat inside the Empowered branch, and the assist helper y2 refuses a
    # unit of the other team and any charmed unit. The roll now follows every successful Enthrall and the call goes
    # straight into the ability queue as an assist. Roll won: 0 calls before, 1 after, and the engine accepts it and
    # the random opponent takes damage. Roll lost or target immune: none. The extra turn when Empowered is unchanged.
    # A stunned target, or one that cannot assist, is not called.
    (
        "maleficent-enthrall-assist",
        'n.ui(this,i,!0)?t&&(this.on().x2(this.snt.Dhn)&&(n.X2(),0<(r=this.vt.$r(this.on(),!0).filter(function(t){return t!=n})).length)&&(i=r[tt.Mx(r.length)])&&n.y2(this.context,i),this.vt.Zd(n)):',
        'n.ui(this,i,!0)?(this.on().x2(this.snt.Dhn)&&(n.X2(),0<(r=this.vt.$r(this.on(),!0).filter(function(t){return t!=n})).length)&&(i=r[tt.Mx(r.length)])&&!n.D2()&&!n.Zr().sf&&n.Nt(0)&&this.vt.Y3(n,n.Nt(0),i,-1,_.Cu,!1,this.on()),t&&this.vt.Zd(n)):',
        "The roll for calling the enthralled target to attack its own side only ran when Empowered, and the call itself was refused.",
    ),
    # March Hare
    # X_: Blind does not stack, it gets longer; the cap now looks at its turns. Measured over 6 hits: 1,2,3,4,5,6
    # turns before; 1,2,3,3,3,3 after.
    (
        "march-hare-blind-cap",
        '(i=t.r2(function(t){return t instanceof PC}).length)<r',
        '(i=t.r2(function(t){return t instanceof PC}).reduce(function(t,n){return t+n.Lu()},0))<r',
        "The maximum of 3 turns of Blind compared the number of effects, which is always 1.",
    ),
    # Max Goof
    # pM, Max Goof's special A: c counts the target's Helpful effects before the steal, `a` holds the stolen ones. 6
    # Helpful, 3 stolen: 6 Magic and 90% before, 3 Magic and 45% now; 1 of 1: unchanged.
    (
        "max-goof-magic-per-stolen",
        's.N2(r.Nt().fn,h*c)',
        's.N2(r.Nt().fn,h*a.length)',
        "Magic was counted by all Helpful effects of the target, not by the stolen ones.",
    ),
    # pM, Max Goof's special A: as max-goof-magic-per-stolen, for the Speed Meter. 6 Helpful, 3 stolen: 6 Magic and
    # 90% before, 3 Magic and 45% now; 1 of 1: unchanged.
    (
        "max-goof-speed-per-stolen",
        'r.ri(s,new st(o*c))',
        'r.ri(s,new st(o*a.length))',
        "Speed Meter was counted by all Helpful effects of the target, not by the stolen ones.",
    ),
    # Megara
    # cO.Ou, Megara's special B: the loop already runs once per Undefeatable, and each round gave n magic.
    # Undefeatable 1 / 2 / 3: 1 / 4 / 9 Magic before, 1 / 2 / 3 now.
    (
        "megara-magic-per-undefeatable",
        'new kFt(!1,n,!0,t.fn)',
        'new kFt(!1,this.vot.B5i,!0,t.fn)',
        "With n Undefeatable she got n times n magic.",
    ),
    # Merida
    # Class M8.cQ removed Invulnerability (A6) in a loop outside the Empowered condition that guards the purge and the
    # unavoidable flag beside it. Measured: without Empowered an invulnerable target lost it and was hit; now it keeps
    # it and the hit is blocked. With Empowered it is removed and hit as before.
    (
        "merida-invulnerable-needs-empowered",
        'var t=s.On();if(t){for(var n=0,i=t.r2(function(t){return t instanceof A6});n<i.length;n++)i[n].g0()',
        'var t=s.On();if(t){for(var n=0,i=s.snt.Cnt&&s.on().e2(Uv)?t.r2(function(t){return t instanceof A6}):[];n<i.length;n++)i[n].g0()',
        "Invulnerability was removed without Empowered too.",
    ),
    # Mickey Mouse
    # RU, Mickey's special A: Zn(0) only queues the revival, so the list `tet` was still empty when the attacks were
    # set up. The revival now happens at once. No teammate left: 0 attacks asked before, 1 now; two teammates alive: 2
    # as before.
    (
        "mickey-revived-teammate-attacks",
        'this.Zn(0,this.cjn)',
        'this.cjn()',
        "A teammate revived by the ability did not attack, because the list of attackers was read before the revival.",
    ),
    # FU: the 4th constructor argument (15%) was ignored and gk stayed 0; its sister classes store it. Minnie: offense
    # +0% before, +15% now; Moana +0%.
    (
        "mickey-sensational-six-bonus",
        'FU=function(u){function t(t,n,i,r){t=u.call(this,t,n)||this;return t.gk=0,',
        'FU=function(u){function t(t,n,i,r){t=u.call(this,t,n)||this;return t.gk=r||0,',
        "The bonus damage of the Sensational Six was handed over but never stored.",
    ),
    # Miguel
    # CT.C1i prioritised only effects with ys() (Stun, Sleep), taken in the order they came; Charm has Bs() instead.
    # Measured with Offense Down, Charm, Silence, Stun, Sleep: level 1 flipped Sleep, level 2 Sleep and Stun, level 5
    # Sleep, Stun and Silence. Now Charm, then Stun, then Sleep; Silence and the rest follow as before.
    (
        "miguel-flip-charm-first",
        'u=r.filter(function(t){return 1==t.ys()})',
        'u=r.filter(function(t){return 1==t.ys()}).sort(function(t,n){return(t instanceof Iw)-(n instanceof Iw)}).concat(r.filter(function(t){return t.Bs()}))',
        "Charm was not among the effects flipped first, and Sleep could go before Stun.",
    ),
    # Mike Wazowski
    # Class lk: the rows Eyi (30% chance) and XCt (1 turn) were never read and no Defense Down was created. Now rolled
    # once for each hit opponent, after Fear, with the same bonus Potency. Measured: no Defense Down before; now 1
    # turn on each of the three opponents when the roll wins, none when it fails.
    (
        "mike-wazowski-defense-down",
        'i.ui(x,u,!0,a)}var s=x.vt.ud',
        'i.ui(x,u,!0,a),x.on().x2(x.snt.Eyi)&&0<x.snt.XCt&&i.ui(x,new $(x.snt.XCt),!0,a)}var s=x.vt.ud',
        "The chance to inflict Defense Down was never rolled although its chance and duration rows exist.",
    ),
    # Minnie Mouse
    # vA.cQ added the Slow to every opponent hit. Measured with the adjacent roll lost: no Sweetened but Slow for 2
    # turns before, neither now. Sweetened ones, and the target, are slowed as before; nobody when attacking. An
    # opponent who already was Sweetened is slowed too.
    (
        "minnie-mouse-slow-sweetened-only",
        '0<f.snt.Fq&&!e&&(',
        '0<f.snt.Fq&&!e&&(0<s.length||r.e2(TFt))&&(',
        "On Defense adjacent opponents were slowed even when they were not Sweetened.",
    ),
    # Mother Gothel
    # Rk.Uut multiplied u2() (current Health) by the row. Measured at 20% Health: 1% of max Health drained, now 5%; at
    # full Health 5% before and after.
    (
        "mother-gothel-drain-max-health",
        's=h.on().u2()*h.snt.NPt',
        's=h.on().Zr().z*h.snt.NPt',
        "The drain was a share of her current Health instead of her max Health.",
    ),
    # Ok.met did not leave out on(). Measured with the highest Offense on her side: she called herself, now the other
    # Villain; with no other Villain nobody comes.
    (
        "mother-gothel-assist-teammate",
        'return!(t.lt()!=u.on().lt()||!t.s3()||!t.O2(X.W3))',
        'return!(t==u.on()||t.lt()!=u.on().lt()||!t.s3()||!t.O2(X.W3))',
        "She could call herself to assist, because the list of Villain teammates contained her.",
    ),
    # Mr Incredible
    # CO, Mr. Incredible's special B: the bonus row is a share (.3) and was added to the damage as points. Raw damage
    # at top level with Mrs. Incredible 7981 before, 10375 (+30%) after; without her 7981 in both.
    (
        "mr-incredible-duo-damage",
        's&&(n+=lmt.T3i(c.Nt().cv,c.on()))',
        's&&(n*=1+lmt.T3i(c.Nt().cv,c.on()))',
        "With Mrs. Incredible the bonus was a fraction of one point of damage.",
    ),
    # Mrs Incredible
    # Ux.TEt: the row (15% per Hero teammate at level 5) was added to the damage as bare points. Measured with 2 Hero
    # teammates: follow-up 8128 before, 10566 (+30%) after; without any: 8128 both.
    (
        "mrs-incredible-followup-bonus",
        't=new U(t+n).Dc(W.Gu),r.un(i,t)',
        't=new U(t*(1+n)).Dc(W.Gu),r.un(i,t)',
        "The follow-up bonus per Hero teammate was added as less than one point of damage instead of a percentage.",
    ),
    # Bx.cQ: the share per Helpful effect was added to the damage as bare points. Measured at 15% per effect: 1 effect
    # +0% before, +15% after; 3 effects +0% before, +45% after; no effect unchanged (16982).
    (
        "mrs-incredible-long-arm-bonus",
        'd.g$.f_t,s=new U(t+s)',
        'd.g$.f_t,s=new U(t*(1+s))',
        "The bonus per Helpful effect was added as points instead of a percentage.",
    ),
    # Bx.cQ copied the effect with its remaining turns (first argument of Ru false). Measured: Offense Up of 3 turns
    # with 1 left was stolen with 1 turn before, with 3 after.
    (
        "mrs-incredible-steal-refreshed",
        'v=a.Ru(!1,!0);v&&h.ui(h,v)',
        'v=a.Ru(!0,!0);v&&h.ui(h,v)',
        "The stolen effect kept its remaining turns instead of starting afresh.",
    ),
    # Vx.H0 asked only for the tag The Incredibles, not for Hero. Measured when Violet is hit: Violet and Syndrome
    # each got 1 Magic before; only Violet after.
    (
        "mrs-incredible-magic-heroes-only",
        'h.O2(X.NY)&&h.ui(this,new kFt(!1,this.Qkt,!0))',
        'h.O2(X.NY)&&h.O2(X.$x)&&h.ui(this,new kFt(!1,this.Qkt,!0))',
        "Magic for The Incredibles Heroes also went to the villain Syndrome.",
    ),
    # H0 runs only after a hit has landed, so an evaded hit never reached it. p5 is the hook for an evade. Measured:
    # evaded hit queues 0 counters before, 1 after; a landed hit whose roll fails: 0 both. Evading the same counter
    # move of another Mrs. Incredible does not answer again, as each counter gives Evade and two of them would never
    # stop. Evading the attack by the roll itself still has no code.
    (
        "mrs-incredible-evade-counter",
        't.prototype.W0=function(t){this.lEt()',
        't.prototype.p5=function(t,n){var i=this.Nt(this.tit);i&&t.source&&!(t.nc instanceof Dx)&&this.vt.Y3(this,i,t.source)},t.prototype.W0=function(t){this.lEt()',
        "Evading never triggered the counter that is guaranteed on Evade.",
    ),
    # Dx.Tt: p8 without a count removes all Harmful effects; the row (1) was used only as the number of calls.
    # Measured with 3 Harmful effects: 0 left before, 2 left after.
    (
        "mrs-incredible-cleanse-one",
        'new p8(0,!0));for(s=0;s<this.g$.E_t',
        'new p8(0,!0,1));for(s=0;s<this.g$.E_t',
        "The counter removed every Harmful effect instead of one.",
    ),
    # Vx.lEt: the third argument of ud (count summoned units) defaults to true. Measured with 2 teammates, one
    # summoned: bonus 15% before, 20% after; none summoned: 15% both.
    (
        "mrs-incredible-non-summoned",
        'i=this.vt.ud(this,!1).length;this.Tkt',
        'i=this.vt.ud(this,!1,!1).length;this.Tkt',
        "Summoned teammates counted for the non-summoned teammate check.",
    ),
    # Cx.U0 asked for Hero and The Incredibles; the tag Downtown Hero was not looked at. Measured on a crit of Judy
    # Hopps: 0% Speed Meter and 0 Magic before, 60% and 1 after; Frozone 60% and 1 both.
    (
        "mrs-incredible-leader-downtown",
        't.mt(this.Z6)&&t.O2(X.$x)&&t.O2(X.NY)&&(0<this.EEt',
        't.mt(this.Z6)&&(t.O2(X.FX)||t.O2(X.$x)&&t.O2(X.NY))&&(0<this.EEt',
        "The crit reward of the leader ability skipped Downtown Heroes outside The Incredibles.",
    ),
    # Mrs Potts
    # Ap.Ot, Mrs. Potts' special B: un() always returns a result object, so testing it was always true and evaded
    # attacks counted as hits; .r5 says whether it landed. Per opponent: teammate 25% before, 10% after, she keeps
    # 25%; an opponent who evades gave 25% before, nothing after.
    (
        "mrs-potts-tea-only-on-hit",
        'r.un(t,n)&&0<r.g$.wxt&&(',
        'r.un(t,n).r5&&0<r.g$.wxt&&(',
        "Opponents who evaded still gave her Speed Meter.",
    ),
    # Ap.Ot, Mrs. Potts' special B: the share for teammates with Continuous Healing has its own row (zqu), which was
    # never read; its gate used her own row. Goes with mrs-potts-teammates-speed-share.
    (
        "mrs-potts-teammates-speed-gate",
        '0<r.g$.wxt)&&r.vt.ud(',
        '0<r.g$.zqu)&&r.vt.ud(',
        "Healed teammates got her own, larger Speed Meter gain, already at levels 2 and 3.",
    ),
    # Ap.Ot, Mrs. Potts' special B: teammates with Continuous Healing got her own share of Speed Meter instead of
    # theirs. Per opponent: teammate 25% before, 10% after, she keeps 25%; an opponent who evades gave 25% before,
    # nothing after.
    (
        "mrs-potts-teammates-speed-share",
        '{r.ri(t,new st(r.g$.wxt))}',
        '{r.ri(t,new st(r.g$.zqu))}',
        "Healed teammates got her own, larger Speed Meter gain.",
    ),
    # Dp, Mrs. Potts' passive at the start of battle: .ap is Defense, Recovery is .at. The amount is turned into a
    # share of the teammate's own Recovery just below. Recovery 4862, Defense 788, share 20%: Aladdin +158 before,
    # +972 after; Moana (0 Recovery) NaN before, 0 after with mrs-potts-recovery-of-zero.
    (
        "mrs-potts-recovery-gift",
        'n=h.on().Zr().ap*h.g$.Pin',
        'n=h.on().Zr().at*h.g$.Pin',
        "The Recovery she grants was worked out from her Defense.",
    ),
    # Dp, the same passive: a teammate with 0 Recovery (Moana) divided by zero and her Recovery became NaN, which any
    # heal worked out from it would carry into the Health. The bonus is a share, so it is 0 there. Recovery 4862,
    # Defense 788, share 20%: Aladdin +158 before, +972 after; Moana (0 Recovery) NaN before, 0 after with
    # mrs-potts-recovery-of-zero.
    (
        "mrs-potts-recovery-of-zero",
        's=n/u.Zr().at;h.ri(u,new Up(s))',
        's=u.Zr().at?n/u.Zr().at:0;h.ri(u,new Up(s))',
        "A teammate without any Recovery got a Recovery that is not a number.",
    ),
    # yp.T0, Mrs. Potts cleansing Sleep: the extra chance was added for any teammate; now only for Kingdom ones
    # (X.AQ). With a roll of .6 (40%, +40% for Kingdom): Moana (Oceanic) cleansed before, not after; Aladdin (Kingdom)
    # cleansed in both; a roll of .3 cleanses all in both.
    (
        "mrs-potts-kingdom-only",
        'n=1:n+=i.$nn',
        'n=1:t.O2(X.AQ)&&(n+=i.$nn)',
        "The bonus chance for Kingdom teammates went to everyone.",
    ),
    # Mulan
    # wd, Mulan's special B: the Slow roll stood only in the loop over the other targets. The primary target now gets
    # its own roll, next to the Stun. With won rolls: Slow on the two others only before, on all three now; lost
    # rolls: none.
    (
        "mulan-slow-on-primary-target",
        'i=new Iw(c.Pq),i=new U(t).Kc(c.on(),i)',
        'i=new Iw(c.Pq),i=c.on().x2(c.Zft)?new U(t).Kc(c.on(),i,new jw(c.tct)):new U(t).Kc(c.on(),i)',
        "The primary target could never get Slow, only the others.",
    ),
    # od.jft, follow-up of Mulan's basic attack: the hit `n` carries the crit chance per Princess, but the bare amount
    # `t` was dealt. With 3 Princesses: crit bonus of the hits 0 and 0 before, 0.15 and 0.15 now.
    (
        "mulan-basic-follow-up-crit",
        'n.Oc(i)),u.rn(r,t).r5',
        'n.Oc(i)),u.un(r,n).r5',
        "The follow-up attack built a hit with the crit bonus and then fired another one without it.",
    ),
    # od.cQ, first hit of Mulan's basic attack: add gft() as both her specials do. With 3 Princesses: crit bonus of
    # the hits 0 and 0 before, 0.15 and 0.15 now.
    (
        "mulan-basic-crit",
        't=gmt.Pft(u.Nt().cv,u.on()),u.rn(n,t)',
        't=new U(gmt.Pft(u.Nt().cv,u.on())),u.on()instanceof sd&&t.Oc(u.on().gft()),u.un(n,t)',
        "The first hit of her basic attack lacked the crit chance per Princess.",
    ),
    # Nala
    # pw, Nala's special A: h is the missing health as a share (0 to 1), the row aat is 1% per percent, so the bonus
    # never got above 1%. Target at 50% health: crit chance 36% -> 36.5% before, 36% -> 86% now; full health: no
    # bonus.
    (
        "nala-crit-chance-per-missing-health",
        'new Fw(i.g$.vat,i.g$.aat*h)',
        'new Fw(i.g$.vat,i.g$.aat*h*100)',
        "The crit chance bonus was 1% of the missing share instead of 1% per 1% missing health.",
    ),
    # mw._at, Nala's passive A: the roll covered the cleanse alone, Harmful Immunity and Guaranteed Crit followed
    # after the comma and always came. Now one roll decides all of it. With a failed roll: immunity 1 and crits 2
    # before, none now; with a won roll unchanged.
    (
        "nala-cleanse-needs-its-roll",
        't instanceof kw&&t.X9t&&t.x2(r.g$.pat)&&(t.X9t.g0(),t.X9t=void 0,t.Vn(G.yF,n,2)),r.ri(t,new Fit(r.g$.Bq));for(var i=0;i<r.g$.vat;i++)r.ri(t,new D6)}',
        'if(t instanceof kw&&t.X9t&&t.x2(r.g$.pat)){t.X9t.g0(),t.X9t=void 0,t.Vn(G.yF,n,2),r.ri(t,new Fit(r.g$.Bq));for(var i=0;i<r.g$.vat;i++)r.ri(t,new D6)}}',
        "Only the cleanse waited for the roll; the immunity and the guaranteed crits came every time.",
    ),
    # Namaari
    # Y8.Hu counted up first and then asked Kst<3. Measured maximum: 20% / 30% / 40% at levels 1 / 3 / 5, now 30% /
    # 45% / 60% as the description says; it still starts again every turn.
    (
        "namaari-damage-reduction-third-step",
        'this.Kst<this.Yst',
        'this.Kst<=this.Yst',
        "Only two of the three steps of the damage reduction were ever added.",
    ),
    # Olaf
    # SA.Kot looked at e.on(), Olaf himself. Measured at level 5: target with 2 Harmful effects got 1 Continuous
    # Healing, now 3 (1 + 2); with 4 also 3 (maximum). Effects on Olaf gave 3 and now have no influence.
    (
        "olaf-harmful-on-target",
        'e.on().r2(function(t){return t.Qu()==Q.Ju}).length),h=0',
        't.r2(function(t){return t.Qu()==Q.Ju}).length),h=0',
        "The additional Continuous Healing counted the Harmful effects on Olaf instead of those on the target.",
    ),
    # Oogie Boogie
    # qH.TEt, follow-up of Oogie Boogie's basic attack: the share restored (eQn, plus cQn against Fear) was missing,
    # all his other hits carry it. Both hits together: +1444 health before, +1691 now; against Fear +2063 and +2416.
    (
        "oogie-boogie-follow-up-drain",
        '(t=new U(t)).Kc(u.on(),new CFt(n,u.g$.EIt))',
        '(t=new U(t).Qc(u.on().eQn+(n.e2(yw)?u.on().cQn:0))).Kc(u.on(),new CFt(n,u.g$.EIt))',
        "The follow-up attack was his only hit that restored no Health.",
    ),
    # Pacha
    # SC. The bonus was added as bare points (0.2 per teammate) and not as a share. Measured with one Kingdom
    # teammate: shield 22092 before, 26510 now (+20%); with none 22092.
    (
        "pacha-shield-per-kingdom",
        'e=n.length,t+=u*e),i.ri(c,new w2(t,0,!0))',
        'e=n.length,t+=r*u*e),i.ri(c,new w2(t,0,!0))',
        "a share was added as bare points",
    ),
    # mC. Kuzco's UNDEFEATABLE stood inside the low-health check meant for the shield. Measured with Kuzco at full
    # health: 0 before, 2 now; at 30% health 2 and the shield as before.
    (
        "pacha-kuzco-always-undefeatable",
        'if(c&&(r.s2()<=c||r.M2())){var u=o;if(e&&r.O2(X.AQ)&&(u+=u*e,a)&&h.ri(r,new rt(a)),h.ri(r,new w2(u)),r instanceof KE)for(var s=0;s<f;s++)h.ri(r,new o4);v&&',
        'if(r instanceof KE)for(var s=0;s<f;s++)h.ri(r,new o4);if(c&&(r.s2()<=c||r.M2())){var u=o;e&&r.O2(X.AQ)&&(u+=u*e,a)&&h.ri(r,new rt(a)),h.ri(r,new w2(u)),v&&',
        "the UNDEFEATABLE for Kuzco was inside the shield's health condition",
    ),
    # VC.H0 asked the marker effect for its shield (always 0) and not the teammate, so any hit counted as a break.
    # Measured: shield 3000 hit for 1000: Protect before, nothing now; broken shield: Protect as before.
    (
        "pacha-shield-broken-check",
        'this.Hkn&&this.a0()<=0&&(this.Hkn=!1',
        'this.Hkn&&t.a0()<=0&&(this.Hkn=!1',
        "the shield of the marker effect was tested, not the shield of the teammate",
    ),
    # Pegasus
    # RR.Fpi was a single true/false. It is now the list of the opponents that resisted Blind or Offense Down.
    # Measured at level 5 when the second one resists: x1.35 on all three, now x1.00 / x1.35 / x1.00; level 4 x1.25;
    # nobody resists or level 3: x1.00.
    (
        "pegasus-resist-bonus-per-opponent-1",
        'o.Fpi=!0,o.g$',
        'o.Fpi=[],o.g$',
        "One flag for the whole attack: as soon as one opponent resisted, everybody took the bonus damage.",
    ),
    # RR.Fpi was a single true/false. It is now the list of the opponents that resisted Blind or Offense Down.
    # Measured at level 5 when the second one resists: x1.35 on all three, now x1.00 / x1.35 / x1.00; level 4 x1.25;
    # nobody resists or level 3: x1.00.
    (
        "pegasus-resist-bonus-per-opponent-2",
        'o.ri(r,u)||(o.Fpi=!1)',
        'o.ri(r,u)||o.Fpi.push(r)',
        "One flag for the whole attack: as soon as one opponent resisted, everybody took the bonus damage.",
    ),
    # RR.Fpi was a single true/false. It is now the list of the opponents that resisted Blind or Offense Down.
    # Measured at level 5 when the second one resists: x1.35 on all three, now x1.00 / x1.35 / x1.00; level 4 x1.25;
    # nobody resists or level 3: x1.00.
    (
        "pegasus-resist-bonus-per-opponent-3",
        'o.ri(r,i)||(o.Fpi=!1)',
        'o.ri(r,i)||o.Fpi.push(r)',
        "One flag for the whole attack: as soon as one opponent resisted, everybody took the bonus damage.",
    ),
    # RR.Fpi was a single true/false. It is now the list of the opponents that resisted Blind or Offense Down.
    # Measured at level 5 when the second one resists: x1.35 on all three, now x1.00 / x1.35 / x1.00; level 4 x1.25;
    # nobody resists or level 3: x1.00.
    (
        "pegasus-resist-bonus-per-opponent-4",
        '(o.Fpi||(r*=1+o.g$.APt)',
        '(o.Fpi.indexOf(i)<0||(r*=1+o.g$.APt)',
        "One flag for the whole attack: as soon as one opponent resisted, everybody took the bonus damage.",
    ),
    # Pete
    # Jd.p7t called splice(index) without the count 1. Measured with two teammates, the first one picked and the roll
    # won: 1 assistant before, 2 now. Roll lost: 1 as before.
    (
        "pete-second-assistant-chance",
        'i.splice(n),(n=u.on())instanceof zd',
        'i.splice(n,1),(n=u.on())instanceof zd',
        "Picking the first assistant threw away every teammate after him, so often nobody was left for the second.",
    ),
    # Jd.p7t gave the second effect to t (the first assistant) instead of n. Measured with two Villains assisting:
    # Offense Up on one of them before, on both now.
    (
        "pete-second-assistant-offense-up",
        'i=new rt(u.E7t),u.ri(t,i),n.X2()',
        'i=new rt(u.E7t),u.ri(n,i),n.X2()',
        "The Offense Up of the second assisting Villain went to the first assistant.",
    ),
    # Platinum Elsa
    # aH. The list was sorted from few to many helpful effects and the first was taken. Measured with 1,3,2 helpful
    # effects: wall on the one with 1 before, on the one with 3 now.
    (
        "platinum-elsa-wall-on-most-buffs",
        '0<(n=r.vt.$r(u,!0)).length&&(n.sort(function(t,n){return t.r2',
        '0<(n=r.vt.$r(u,!0)).length&&(n.sort(function(n,t){return t.r2',
        "the sort order was reversed",
    ),
    # aH. Row {7} (20-30% offense of EMPOWERED) was never read: the effect only replaced the 4 removed Snowflakes
    # (40%). Measured offense: x1.40 before, x1.70 now.
    (
        "platinum-elsa-empowered-offense-row",
        'new dH(u,r.g$.GFn,',
        'new dH(u,r.g$.GFn+r.g$.X0s,',
        "the row with the EMPOWERED offense was never read",
    ),
    # Platinum Minnie
    # Class tD: yii is a share (20 to 40%) of the shield Uii but was given as points. Measured at 30%: Platinum and
    # Mickey teammates got 0.3 points more than the 1544 of the others, now 463 more. Other teammates are unchanged.
    (
        "platinum-minnie-extra-shield",
        'new w2(r.g$.yii)',
        'new w2(r.g$.yii*r.g$.Uii)',
        "The extra Shield was given as a fraction of one point and not as a share of the Shield.",
    ),
    # Pluto
    # xj.Tt used sort(function(t){return t.Zr().ap}). Measured on Defense with 300 / 100 / 200: the Taunt went to 200,
    # now to 100; two other orders are right before and after; on Offense the chosen target as before.
    (
        "pluto-lowest-defense-target",
        '.sort(function(t){return t.Zr().ap})).length',
        '.sort(function(t,n){return t.Zr().ap-n.Zr().ap})).length',
        "The comparator of the sort looked at one unit only, so the list was not sorted by Defense.",
    ),
    # Pocahontas
    # sB, Pocahontas' leader ability: the role bonuses are for Hero teammates, but only the extra Wilds bonus asked
    # for Hero ($x). Scar (Villain) +16% Offense before, none after; Simba and Pocahontas (Heroes) keep their +20%
    # Defense and +14%.
    (
        "pocahontas-leader-heroes",
        'i.O2(X.Av)?i.ui(this.Z6,new hB(',
        '!i.O2(X.$x)?0:i.O2(X.Av)?i.ui(this.Z6,new hB(',
        "Her leader ability also strengthened Villains.",
    ),
    # sB.O0, the same leader bonus for characters who enter later (summoned, revived).
    (
        "pocahontas-leader-heroes-later",
        't.mt(this.Z6)&&(t.O2(X.Av)?t.ui(this.Z6,new hB(',
        't.mt(this.Z6)&&t.O2(X.$x)&&(t.O2(X.Av)?t.ui(this.Z6,new hB(',
        "Her leader ability also strengthened Villains.",
    ),
    # Pooh
    # _H (Piglet). Its cleanse called a2(Q.Ju) without a count, so every harmful effect went, from level 1 on, and the
    # level row (0, then 1 from level 4) was never read. Now the row is carried on Piglet, also when he hops on.
    # Measured: 3 harmful -> 0 before; now 2 at levels 4-5, 3 at 1-3.
    (
        "pooh-piglet-cleanse-count-row",
        'i&&(t=new _H(1,i,s,h,u,o,e,f,c),n.ri(i,t))',
        'i&&((t=new _H(1,i,s,h,u,o,e,f,c)).PWt=n.g$.PWt,n.ri(i,t))',
        "Piglet's cleanse ignored its count row and removed every harmful effect at every level",
    ),
    # _H (Piglet). Its cleanse called a2(Q.Ju) without a count, so every harmful effect went, from level 1 on, and the
    # level row (0, then 1 from level 4) was never read. Now the row is carried on Piglet, also when he hops on.
    # Measured: 3 harmful -> 0 before; now 2 at levels 4-5, 3 at 1-3.
    (
        "pooh-piglet-cleanse-count-hop",
        'this.PLn,this.jLn,this.RLn,this.FLn),t.ui(n,i)',
        'this.PLn,this.jLn,this.RLn,this.FLn),i.PWt=this.PWt,t.ui(n,i)',
        "Piglet's cleanse ignored its count row and removed every harmful effect at every level",
    ),
    # _H (Piglet). Its cleanse called a2(Q.Ju) without a count, so every harmful effect went, from level 1 on, and the
    # level row (0, then 1 from level 4) was never read. Now the row is carried on Piglet, also when he hops on.
    # Measured: 3 harmful -> 0 before; now 2 at levels 4-5, 3 at 1-3.
    (
        "pooh-piglet-cleanse-count",
        't.a2(Q.Ju),t.c2(function(t){return t instanceof r}))},r.prototype.zLn',
        'this.PWt&&t.a2(Q.Ju,this.PWt),t.c2(function(t){return t instanceof r}))},r.prototype.zLn',
        "Piglet's cleanse ignored its count row and removed every harmful effect at every level",
    ),
    # MH.Hu. The shield it reads is what is LEFT after the hit, so a hit that broke the shield did nothing and one
    # that left some shield popped the Balloon, even without any Balloon. The shield is now noted before the hit (C5).
    # Measured: shield 1000, hit 3000: nothing before, now Tumbled Over and +2 Magic; shield 3000, hit 2000: popped
    # before, now not.
    (
        "pooh-balloon-shield-before-hit",
        't.prototype.Hu=function(t){var n=this.a0(),i=0<n,r=bjt._Ln(',
        't.prototype.C5=function(){this.sLn=this.a0()},t.prototype.Hu=function(t){var n=this.a0(),i=0<n,r=bjt._Ln(',
        "the shield was read after the hit, so the Balloon burst when the shield held and not when it broke",
    ),
    # MH.Hu. The shield it reads is what is LEFT after the hit, so a hit that broke the shield did nothing and one
    # that left some shield popped the Balloon, even without any Balloon. The shield is now noted before the hit (C5).
    # Measured: shield 1000, hit 3000: nothing before, now Tumbled Over and +2 Magic; shield 3000, hit 2000: popped
    # before, now not.
    (
        "pooh-balloon-breaks-with-shield",
        'i&&t.gk>=n&&(this.kLn=!0',
        '0<this.sLn&&!i&&this.Kr()&&this.e2(SH)&&(this.kLn=!0',
        "the shield was read after the hit, so the Balloon burst when the shield held and not when it broke",
    ),
    # IH.Du multiplied the two reductions, so on defense he took MORE damage than on attack. The additional share is
    # now added. Measured on defense, rows 25%+25%: 94% of the damage before, 50% now; rows 35%+35%: 88% before, 30%
    # now. On attack unchanged (75% / 65%).
    (
        "pooh-tumbled-over-on-defense",
        't*=this.eNn;return this.o0()&&this.PPn&&(t*=this.fNn),-t',
        'return-t*(this.eNn+(this.PPn?this.fNn:0))',
        "the additional reduction on defense was multiplied instead of added",
    ),
    # BH (leader). The roll guarded only the heal: the lethal hit was always cancelled, also at level 1 where the
    # chance is 0, and no Invincibility was given. Now a won roll heals, cancels the hit and grants Invincibility,
    # taken away at the end of the turn; a lost roll does nothing. Measured: level 1 survived, now not; hit of 400
    # later in the turn took 400, now 0; the next turn hits land again. The hit is compared with health plus shield,
    # so one that the shield absorbs does not use the save up.
    (
        "pooh-leader-chance-guards-the-save",
        'return i&&i.e2(_H)&&t>i.u2()?(i.x2(this.bNn)&&this.Mn(i,new Wo(this.TLn)),this.MNn=!0,-t):0',
        'return i&&(this.MNn||i.e2(_H)&&t>=i.u2()+i.a0()&&i.x2(this.bNn)&&(this.Mn(i,new Wo(this.TLn)),i.ui(i,this.inv=new A6(1),!1),this.MNn=!0))?-t:0',
        "the chance guarded only the heal, the save itself always happened, and no Invincibility was given",
    ),
    # BH (leader). The roll guarded only the heal: the lethal hit was always cancelled, also at level 1 where the
    # chance is 0, and no Invincibility was given. Now a won roll heals, cancels the hit and grants Invincibility,
    # taken away at the end of the turn; a lost roll does nothing. Measured: level 1 survived, now not; hit of 400
    # later in the turn took 400, now 0; the next turn hits land again. The effect also registers for the end of the
    # turn now, without which the saved teammate stayed immortal. One save per teammate.
    (
        "pooh-leader-invincibility-ends-with-turn",
        'this.MNn&&(this.MNn=!1,n=this.o0())&&n.c2(function(t){return t instanceof i})},i.prototype.Rs=function(){return this.MNn}',
        'this.MNn&&(this.MNn=!1,this.inv&&!this.inv.c0()&&this.inv.g0(),n=this.o0())&&(n.c2(function(t){return t instanceof i}),n.X2())},i.prototype.yu=function(){this.vt.yh.Ih(A.Uh,this)},i.prototype.Rs=function(){return this.MNn}',
        "the chance guarded only the heal, the save itself always happened, and no Invincibility was given",
    ),
    # AH (leader, Tigger's speed). It took the highest speed MULTIPLIER of the field as a bonus share, so Tigger got
    # about +101% (200 -> 402), and at levels 1-2 the zero row gave 0/0 (speed NaN). It now takes the fastest speed +
    # 1 as his base: 200 -> 201 with the fastest at 200, untouched at levels 1-2, +3% per 2 Charged kept.
    (
        "pooh-tigger-fastest-speed",
        'e.Zr().J1.Rf()>s&&(s=e.Zr().J1.Rf())}return u._Nn=s',
        'e.Zr().au>s&&(s=e.Zr().au)}return u._Nn=s',
        "Tigger's leader bonus used a speed multiplier as if it were a speed",
    ),
    # AH (leader, Tigger's speed). It took the highest speed MULTIPLIER of the field as a bonus share, so Tigger got
    # about +101% (200 -> 402), and at levels 1-2 the zero row gave 0/0 (speed NaN). It now takes the fastest speed +
    # 1 as his base: 200 -> 201 with the fastest at 200, untouched at levels 1-2, +3% per 2 Charged kept.
    (
        "pooh-tigger-speed-share",
        'var t=this._Nn+this.d2t;return t+=this.kNn*',
        'if(!this.ENn)return 0;var t=(this._Nn+100*this.d2t)/this.Ckn.xn.Df().au-1;return t+=this.kNn*',
        "Tigger's leader bonus used a speed multiplier as if it were a speed",
    ),
    # _H has the hook for added effects (T0) but registered for damage. Measured: healed 0 before, heals and hops now.
    (
        "pooh-piglet-hears-harmful-effects",
        'r.prototype.yu=function(){this.vt.yh.Ih(A.j9,this);var t=this.Pn;',
        'r.prototype.yu=function(){this.vt.yh.Ih(A.Q9,this);var t=this.Pn;',
        "Piglet's chance when his teammate is inflicted with a Harmful effect never came.",
    ),
    # The matching end of the registration in pooh-piglet-hears-harmful-effects.
    (
        "pooh-piglet-hears-harmful-effects-end",
        'r.prototype.Uu=function(){this.vt.yh.Hh(A.j9,this),this.zLn()}',
        'r.prototype.Uu=function(){this.vt.yh.Hh(A.Q9,this),this.zLn()}',
        "Piglet's chance when his teammate is inflicted with a Harmful effect never came.",
    ),
    # Powerline
    # KB, Powerline's basic attack: the Empowered bonus had no condition; same test as for the repeat a few lines
    # below. Not Empowered 6378 before, 5102 (the base) after; Empowered 6378 in both.
    (
        "powerline-empowered-bonus",
        'this.eGt*(1+t*this.IXn+this.BXn)',
        'this.eGt*(1+t*this.IXn+(this.OXn&&this.OXn.e2(Uv)?this.BXn:0))',
        "The bonus damage for Empowered was always added.",
    ),
    # YB, Powerline's special B: the chance is per Charged like the Speed Meter beside it, but was rolled flat. With
    # 0, 1, 3 Charged: 30% each time before; 0%, 30%, 90% after.
    (
        "powerline-powersurge-per-charged",
        'h.on().x2(h.$Xn)',
        'h.on().x2(h.$Xn*h.on().r2(function(t){return t instanceof it}).length)',
        "The chance for Powersurge did not grow with Charged.",
    ),
    # ZB (Electrifying Entrance): two Kc calls on one hit, only the last effect survives. Both effects now go into one
    # call. Measured in Club Conquest with a won Blind roll: every opponent Stun 1 and Blind 0 before, both 1 now.
    # Lost roll: only Stun; outside Club Conquest: only Blind, both as before.
    (
        "powerline-blind-and-stun",
        'o&&h.xYn&&(u=new Iw(h.wYn),s.Kc(h.on(),u))',
        'o&&h.xYn&&(u?s.Kc(h.on(),u,new Iw(h.wYn)):s.Kc(h.on(),new Iw(h.wYn)))',
        "In Club Conquest the Stun pushed out the Blind, because Kc replaces the effects of a hit.",
    ),
    # Program (Event Enemy)
    # $W, special attack of the event enemy Program (unit ZW, 3667354290875560; events Stand Out, To Infinity, Gizmo's
    # Tech Training and the Endurance tower): two Kc calls on one hit, only the last effect survives. Its chance for
    # Vulnerable is 100%, so the target was never stunned although the Stun row is 1. Measured on the target: Stun 0
    # and Vulnerable 1 before, both 1 now; with that chance set to 0: Stun only, as before. This makes the enemy
    # stronger.
    (
        "program-stun-and-vulnerable",
        'h.on().x2(h.lFi))&&(r=new fC,s.Kc(h.on(),r))',
        'h.on().x2(h.lFi))&&s.Kc(h.on(),r,new fC)',
        "The Vulnerable of the Program's special attack pushed out the Stun, because Kc replaces the effects of a hit.",
    ),
    # Pumbaa
    # e_.Tt counted all teammates without a category test. Measured with two teammates: 50% whoever they are; now 45%
    # with one from The Lion King and 40% with none.
    (
        "pumbaa-lion-king-offense-down",
        't=a.vt.ud(v,!1).length,',
        't=a.vt.ud(v,!1).filter(function(t){return t.O2(X.DY)}).length,',
        "The Offense Down chance grew with every teammate instead of every 'The Lion King' teammate.",
    ),
    # Quorra
    # Class Wp: the chained hits reused c, the damage of the main hit. Row RIt.gas (text value {3}) was only read by
    # an unused holder. Measured at level 5: main 2.5 x offense, chain 2.5 before and 2.075 now; the bonus per Evade
    # still applies to both (3 Evades: 3.25 and 2.698).
    (
        "quorra-chain-damage-row",
        'i.un(n,new U(c).Jc()).t5',
        'i.un(n,new U(RIt.gas(i.Nt().cv,i.on())*(1+h.Qrn())).Jc()).t5',
        "Chained opponents took the damage of the main target; the row with the chain damage was never used.",
    ),
    # Class Np.Qrn asks for the passive, but on the avatar the slot is disabled (so that it is not summoned again) and
    # Nt() gives undefined. z2() is true for a disabled slot. Measured with the slot disabled: basic attack 1.913 x
    # offense with 0, 1 and 3 Evades before; now 1.913, 2.104 and 2.486 (+10% each), like Quorra herself.
    (
        "quorra-avatar-evade-bonus",
        'return this.Nt(this.$nt)&&(t=',
        'return(this.Nt(this.$nt)||this.z2(this.$nt))&&(t=',
        "The avatar's own passive slot is switched off so that it is not summoned again, and that also took away its bonus damage per Evade.",
    ),
    # Ralph
    # jP.Iwi cleanses PWt effects at once (so that he can act), then the ability NP it queues cleansed PWt more.
    # Measured with 5 harmful effects: level 1 (1) lost 2, level 4 (2) lost 4, level 5 (3) lost all 5; now 1, 2 and 3.
    # The ability only uses up what the first cleanse left over, so a stun that lands just after the trigger is still
    # removed.
    (
        "ralph-cleanse-once-1",
        'this.oPt=!0,this.ywi(this,this.rut.PWt),',
        'this.oPt=!0,this.cwd=this.r2(function(t){return t.Qu()==Q.Ju}).length,this.ywi(this,this.rut.PWt),this.cwd-=this.r2(function(t){return t.Qu()==Q.Ju}).length,',
        "His passive cleansed the promised number of effects twice, once when it triggered and once again in the ability it starts.",
    ),
    # jP.Iwi cleanses PWt effects at once (so that he can act), then the ability NP it queues cleansed PWt more.
    # Measured with 5 harmful effects: level 1 (1) lost 2, level 4 (2) lost 4, level 5 (3) lost all 5; now 1, 2 and 3.
    # The ability only uses up what the first cleanse left over, so a stun that lands just after the trigger is still
    # removed.
    (
        "ralph-cleanse-once-2",
        'n=h.snt.PWt;',
        'n=h.snt.PWt-(h.on().cwd||0);',
        "His passive cleansed the promised number of effects twice, once when it triggered and once again in the ability it starts.",
    ),
    # LP.wut called a3() (never revivable) only if the base damage exceeded the Health before the hit. Measured:
    # killed only by the critical hit = revivable, a target saved at 1 Health = marked for the rest of the battle. Now
    # the mark is set before the hit and taken back when the target is still alive; level 3 stays without it.
    (
        "ralph-game-over-no-revive",
        'u>t.u2()&&0<h.snt.Jwi&&t.a3(),h.un(t,s)',
        'r=t.xn.D3,0<h.snt.Jwi&&t.a3(),h.un(t,s),t.Kr()&&(t.xn.D3=r)',
        "The mark that forbids reviving was set by comparing the bare damage with the target's Health before the hit, so a kill through a critical hit could be revived and a survivor kept the mark.",
    ),
    # Randall Boggs
    # R_.Tt (Sneak Attack) queued the bonus GYt (F_, +50% Offense) only inside the loop of repeats, so the first hit
    # gave nothing. Measured in a raid with four repeats: hits of 100/100/150/200/250% before, 100/150/200/250/300%
    # now. Outside raids unchanged.
    (
        "randall-boggs-first-hit-raid-offense",
        'this.Zn(this.SW,this.cQ);for(s=0;s<u;s++)this.Zn(this.BN-this.SW,this.w$)',
        'this.Zn(this.SW,this.cQ),this.Zn(this.hAt,this.GYt);for(s=0;s<u;s++)this.Zn(this.BN-this.SW,this.w$)',
        "Only the repeated hits gave the raid Offense bonus; the first hit gave none.",
    ),
    # L_.nZt (Elite Scarer) counted feared opponents and multiplied them by row {1}; row {2} was never read. Measured:
    # 30% of max Health without and 100% (120% asked) with three feared opponents, whatever the team. Now {1} plus {2}
    # per 'Monsters, Inc.' teammate, himself not counted: 40% with Mike, 30% without, Fear has no influence.
    (
        "randall-boggs-monsters-inc-heal",
        'return!t.mt(n.on())&&t.e2(yw)}).length,t=(n.ZYt+n.ZYt*t)*n.on().Zr().z',
        'return t.mt(n.on())&&t!=n.on()&&t.O2(X.JX)}).length,t=(n.ZYt+dyt.L8s(n.Nt().cv,n.on())*t)*n.on().Zr().z',
        "The heal of the passive counted opponents with Fear at 30% each instead of 'Monsters, Inc.' teammates at 10% each.",
    ),
    # Rapunzel
    # Rapunzel, passive A (aT): the cleanse went to Rapunzel herself. It now goes to the Princess who is healed.
    # Princess with 2 Harmful effects: 2 left before (Rapunzel lost one), 1 left after. Another category: none
    # cleansed in both.
    (
        "rapunzel-cleanse-princess",
        't=new p8(0,!0,this.rut.PWt),this.ui(this,t,!1))',
        't=new p8(0,!0,this.rut.PWt),n.ui(this,t,!1))',
        "The cleanse is applied to Rapunzel instead of the healed Princess.",
    ),
    # Rapunzel, leader (lT): a unit entering the battle was tested for Princess but not for the team. The team test is
    # added. Princess opponent arriving: bonus before, none after. Princess teammate: bonus in both.
    (
        "rapunzel-leader-own-team",
        't.O2(X.jF)&&t.ui(this.Z6,new xT(',
        't.mt(this.Z6,!0)&&t.O2(X.jF)&&t.ui(this.Z6,new xT(',
        "A Princess opponent who arrives later also gets the leader bonus.",
    ),
    # Raya
    # qg.Hu counted up first and then asked Kst<3 (same slip as Namaari). Measured maximum: 20% / 30% / 40% at levels
    # 1 / 2 / 4, now 30% / 45% / 45%. The 45% cap of the description is applied, because three steps of 20% would pass
    # it.
    (
        "raya-evasion-third-step",
        'this.Kst<this.W6n)&&(this.Q6n+=this.v2t)',
        'this.Kst<=this.W6n)&&(this.Q6n=Math.min(.45,this.Q6n+this.v2t))',
        "Only two of the three steps of the bonus Evasion were ever added.",
    ),
    # Robin Hood
    # Robin Hood, special A (BO): two nested loops extended the same effects again and again. The outer loop now runs
    # once at most. Helpful effects of 2 turns became 5 turns before, 3 after. With one effect to extend: 3 in both.
    # Level without the row: none.
    (
        "robin-hood-rally-extend",
        ',u=0;u<f.G3i;u++)for(var s=0,',
        ',u=0;u<Math.min(1,f.G3i);u++)for(var s=0,',
        "The same effects are extended once per effect, 3 turns instead of 1.",
    ),
    # Robin Hood, special B (AO): the bonus share was added to the damage as a bare number. It now multiplies the
    # damage. Damage before Defense, x Offense: 2.150 at any Health before; 2.795 at full (+30%), 2.472 at half
    # (+15%), 2.156 at 1% after.
    (
        "robin-hood-trick-shot-bonus",
        'n=(n=new U(n+t).Dc(W.Gu)).Rc(r.mTn)',
        'n=(n=new U(n*(1+t)).Dc(W.Gu)).Rc(r.mTn)',
        "The Health bonus is added as at most 0.3 damage instead of 30%.",
    ),
    # Sally
    # GM read an older value table (yUt) and the current one of this ability (DUt) was unused. Measured: heal with
    # PUMPKIN SHIELD x1.30 before, x2.00 now; UNDEFEATABLE chance 100% before, 30% now; heal without it equal.
    (
        "sally-passive-value-table",
        'n.snt=yUt.V$(n),n.Qit',
        'n.snt=DUt.V$(n),n.Qit',
        "an outdated value table was read",
    ),
    # Scar
    # zA.Tt looped to 3 instead of cHt.lbs. Measured with Stealth: 3 at every level (at level 1 with 0 turns), now 0 /
    # 1 / 1 / 2 / 2; without Stealth none.
    (
        "scar-continuous-damage-count",
        'i=0;i<3;i++)n.push(new Z(h,o))',
        'i=0;i<cHt.lbs(u.Nt().cv,u.on());i++)n.push(new Z(h,o))',
        "The number of Continuous Damage effects was a fixed 3 and its row was never read.",
    ),
    # Scrooge Mcduck
    # hE, Scrooge's special A: the list of possible numbers stopped one short of its maximum. Rows 2 - 3: always 2
    # before, 2 or 3 now.
    (
        "scrooge-chain-maximum",
        'h=this.hRt;h<this.uRt;h++',
        'h=this.hRt;h<=this.uRt;h++',
        "The highest number of chain targets was never drawn.",
    ),
    # Sergeant Calhoun
    # vU.ptt asked e2(Iw||$Q||yz), which is e2(Iw). Measured: Stagger 100% before, 200% now; Stun 200%, Sleep and no
    # effect 100% as before.
    (
        "sergeant-calhoun-stagger",
        'u.e2(Iw||$Q||yz)',
        '(u.e2(Iw)||u.e2($Q)||u.e2(yz))',
        "The bonus against Stun or Stagger worked only for Stun.",
    ),
    # Shan Yu
    # Xp.jt rolled Csn ({2} = 1 turn) instead of gsn ({1}). Measured at level 2 with a failed roll: Crit Chance Up
    # before, none now; the chance asked is 50%. Level 1 (0) and 4-5 (100%) unchanged.
    (
        "shan-yu-crit-chance-roll",
        'this.on().x2(this.Csn)',
        'this.on().x2(this.gsn)',
        "The chance for Crit Chance Up was taken from the row of its duration, so it always succeeded.",
    ),
    # Shank
    # q_.cQ, Shank's basic attack: the caller rolls DJ, then TZt rolled it again for a new Slow, 25% in place of 50%.
    # 2000 hits: Slow 23.9% and Haste 24.6% before, 47.7% and 48.7% now (rows 50%).
    (
        "shank-slow-one-roll",
        'n.TZt(i,r.g$.Fq,r.g$.PZt,r.g$.DJ)',
        'n.TZt(i,r.g$.Fq,r.g$.PZt,1)',
        "The chance for Slow was rolled twice in a row.",
    ),
    # q_.cQ, Shank's basic attack: as shank-slow-one-roll, for her own Haste. 2000 hits: Slow 23.9% and Haste 24.6%
    # before, 47.7% and 48.7% now (rows 50%).
    (
        "shank-haste-one-roll",
        'n.DZt(n,r.g$.Fz,r.g$.jZt,r.g$.jz)',
        'n.DZt(n,r.g$.Fz,r.g$.jZt,1)',
        "The chance for Haste was rolled twice in a row.",
    ),
    # Shere Khan
    # AE, Shere Khan's special A: !1 (cannot be resisted) was fixed, but it belongs to attacks from Stealth only.
    # Without Stealth: never resistible before, resistible after; with Stealth unchanged.
    (
        "shere-khan-stealth-only-unresistible",
        'i.ui(r.on(),t,!1))},r.UQt=!1,',
        'i.ui(r.on(),t,!r.on().e2(O_)))},r.UQt=!1,',
        "Continuous Damage could never be resisted, with or without Stealth.",
    ),
    # Simba
    # qR. The opponent with the lowest health could be the target itself, which already had Fear, so nobody else got
    # it. The target is now left out. Measured with the target at the lowest health: Fear on 1 opponent before, on 2
    # now; with another target unchanged.
    (
        "simba-fear-on-another-opponent",
        's.x2(u.g$.FSi))&&0<(t=t.filter(function(t){return t.Kr()}).sort(function(t,n){return t.s2()-n.s2()})).length&&u.ri(t[0],new yw(n))',
        's.x2(u.g$.FSi))&&0<(i=t.filter(function(t){return t.Kr()&&t!=h}).sort(function(t,n){return t.s2()-n.s2()})).length&&u.ri(i[0],new yw(n))',
        "the target itself could be chosen as the other opponent",
    ),
    # Rafiki's assist (row {4}) was rolled only in the basic WR; the text says any attack. The same roll now stands in
    # his two attacking specials. Measured with a winning roll: specials called nobody, now Rafiki; with a losing roll
    # nobody, as before.
    (
        "simba-rafiki-assists-special-a",
        'return!!h&&(t=s.Hn(),n=s.Hn().N(h.Hn()).tt().Q(2),i=this.i9(h),r=h.O2(X.W3)',
        'return!!h&&(s instanceof QR&&!s.w2()&&Math.random()<s.rut.BSi&&(t=s.VSi())&&t.y2(this.context,h),t=s.Hn(),n=s.Hn().N(h.Hn()).tt().Q(2),i=this.i9(h),r=h.O2(X.W3)',
        "Rafiki's assist was rolled only for the basic attack",
    ),
    # Rafiki's assist (row {4}) was rolled only in the basic WR; the text says any attack. The same roll now stands in
    # his two attacking specials. Measured with a winning roll: specials called nobody, now Rafiki; with a losing roll
    # nobody, as before.
    (
        "simba-rafiki-assists-special-b",
        'if(r){for(var t=i.Hn(),u=this.i9(r),s=(3*this.g$.Ent-r.Zr().ap)/3',
        'if(r){var t;i instanceof QR&&!i.w2()&&Math.random()<i.rut.BSi&&(t=i.VSi())&&t.y2(this.context,r);for(var t=i.Hn(),u=this.i9(r),s=(3*this.g$.Ent-r.Zr().ap)/3',
        "Rafiki's assist was rolled only for the basic attack",
    ),
    # QR.H0. (health left + damage) / max health - health share now gives the share lost; without the brackets 17121.6
    # was counted for a loss of 30%, now 0.30. See simba-shield-per-lost-health. Capped at the health really lost:
    # overkill and damage a shield absorbed are no lost health.
    (
        "simba-lost-health-share",
        'this.wSi+=n.gk,t=t.u2()+n.gk/t.Zr().z-t.s2()',
        'this.wSi+=n.gk,t=Math.min(1,(t.u2()+n.gk)/t.Zr().z)-t.s2()',
        "missing brackets mixed health points with a share",
    ),
    # QR.H0 and KR. Health points were added to a health share (missing brackets), and the shield bonus was added as
    # bare points instead of a share per {5} of health lost. Measured: a teammate lost 30%: shield +1.6% before, +29%
    # now (whole percents); lost 10%: +9%. Nothing lost: unchanged.
    (
        "simba-shield-per-lost-health",
        'r+=s.g$.KSi*h.lSi',
        'r+=r*s.g$.KSi*Math.floor(h.lSi/(s.g$.BYn||1)+1e-3)',
        "the shield bonus was added as bare points and its step row was never read",
    ),
    # nF (Enraged). The defense value was returned by YSi, which the engine never asks; the defense hook is ss.
    # Measured: Simba offense/health x1.10, defense x1.00 before, x1.10 now; teammates x1.05 each.
    (
        "simba-leader-defense",
        't.prototype.YSi=function(){return this.f6t}',
        't.prototype.ss=function(){return this.f6t}',
        "the defense bonus sat in a method the engine never calls",
    ),
    # Sleepy
    # Dd. A break left the loop after the first Miner. Measured: speed meter +25% for one of three Miners before, for
    # all three now.
    (
        "sleepy-all-miners-speed",
        'i.ui(r,new st(o,!0),!1),i.X2();break}}),this.on().x2(t)',
        'i.ui(r,new st(o,!0),!1),i.X2()}}),this.on().x2(t)',
        "the loop stopped after the first Miner",
    ),
    # Snow White
    # cD.q0 asked for the target on the attacker's own side. Measured: Jasmine attacks an opponent: no assist before,
    # assist on that opponent after; assists, a non-Princess, Snow White herself and an opponent's attack: none both.
    (
        "snow-white-birds-assist",
        'i.mt(t.Pn,!0)&&!(i instanceof WV)',
        '!i.mt(t.Pn,!0)&&!(i instanceof WV)',
        "The Little Birds never assisted because attacker and target had to be teammates.",
    ),
    # cD.H0 asked for the attacker on the victim's side. Measured: Snow White hit: no counter before, always after;
    # Jasmine hit: none before, by the roll after; Aladdin, an opponent or the birds hit: none both.
    (
        "snow-white-birds-counter",
        'i.mt(t,!0)&&t.O2(X.jF)&&!this.Vfn',
        'this.mt(t,!0)&&!this.mt(i,!0)&&t.O2(X.jF)&&!this.Vfn',
        "The Little Birds never countered because attacker and victim had to be teammates.",
    ),
    # Needs all snow-white-intercept fixes. XV.Du never looked at whose turn it is. Measured on an area hit of
    # 1,000,000 at level 5: in the opponent's own turn 85% intercepted before, 70% after; outside it 85% both; single
    # target hits none both.
    (
        "snow-white-intercept-attacker",
        'if(n.Vc){var n=n.nc,i=this.Dln()',
        'if(n.Vc){var r=n.source,n=n.nc,i=this.Dln()',
        "The extra intercept needs the attacker, which the code dropped.",
    ),
    # Needs all snow-white-intercept fixes. XV.Du never looked at whose turn it is. Measured on an area hit of
    # 1,000,000 at level 5: in the opponent's own turn 85% intercepted before, 70% after; outside it 85% both; single
    # target hits none both.
    (
        "snow-white-intercept-off-turn",
        '(t-i)*(this.Cln+this.Iln)',
        '(t-i)*(this.Cln+(r&&r.e3()?0:this.Iln))',
        "The extra 15% intercept applied in the opponent's own turn too.",
    ),
    # Three parts that belong together: the engine passes the hit to the effect that saves a unit from defeat, and
    # YV.h0 aims the counter at its source. The other effects with such a hook take no argument and are unchanged.
    # Measured on a lethal direct hit: counter aimed at Snow White herself and no Miner called before; aimed at the
    # attacker and Doc called on him after.
    (
        "snow-white-last-hit-attacker-1",
        'V.g0(),V.h0())',
        'V.g0(),V.h0(n))',
        "After a direct lethal hit the Miners were sent at Snow White herself, which stops the counterattack.",
    ),
    # Three parts that belong together: the engine passes the hit to the effect that saves a unit from defeat, and
    # YV.h0 aims the counter at its source. The other effects with such a hook take no argument and are unchanged.
    # Measured on a lethal direct hit: counter aimed at Snow White herself and no Miner called before; aimed at the
    # attacker and Doc called on him after.
    (
        "snow-white-last-hit-attacker-2",
        't.prototype.h0=function(){var t,n=this.o0();n&&n instanceof WV',
        't.prototype.h0=function(i){var t,n=this.o0();n&&n instanceof WV',
        "After a direct lethal hit the Miners were sent at Snow White herself, which stops the counterattack.",
    ),
    # Three parts that belong together: the engine passes the hit to the effect that saves a unit from defeat, and
    # YV.h0 aims the counter at its source. The other effects with such a hook take no argument and are unchanged.
    # Measured on a lethal direct hit: counter aimed at Snow White herself and no Miner called before; aimed at the
    # attacker and Doc called on him after.
    (
        "snow-white-last-hit-attacker-3",
        'this.vt.Z3(n,this.PCt,n,0,_.Un)',
        'this.vt.Z3(n,this.PCt,i&&i.source||n,0,_.Un)',
        "After a direct lethal hit the Miners were sent at Snow White herself, which stops the counterattack.",
    ),
    # Sox
    # Sox, basic (d_): the bonus was permanent and the clean-up looked for it on Sox, not on the teammate who has it.
    # It now lasts until the end of the current turn, as other assist bonuses do. Crit power of the teammate over
    # three uses: 1.90, 2.15, 2.40 before; 1.90 each time after, and 1.65 again when the turn ends.
    (
        "sox-assist-crit-power",
        'd_=function(i){function t(t,n){t=i.call(this,t)||this;return t.gk=n,t.k0(E.mh)',
        'd_=function(i){function t(t,n){t=i.call(this,t)||this;return t.gk=n,t.k0(E.Ch)',
        "The assist bonus on the called teammate is never removed and grows with every use.",
    ),
    # Sox, special A (w_): Sleep and Slow were inflicted without the 50% bonus Potency (row NIs). The bonus handed to
    # the resist check is 0 before and 0.5 after for both effects. (Part 1 of 2.)
    (
        "sox-sleep-potency-1",
        't=new qa(n._Gt,!0),n.ri(i,t)',
        '(t=new qa(n._Gt,!0)).p0(n.g$.NIs),n.ri(i,t)',
        "The bonus Potency row is stored and never used.",
    ),
    # Sox, special A (w_): Sleep and Slow were inflicted without the 50% bonus Potency (row NIs). The bonus handed to
    # the resist check is 0 before and 0.5 after for both effects. (Part 2 of 2.)
    (
        "sox-sleep-potency-2",
        't=new jw(n.SGt),n.ri(i,t)',
        '(t=new jw(n.SGt)).p0(n.g$.NIs),n.ri(i,t)',
        "The bonus Potency row is stored and never used.",
    ),
    # Sox, passive A (l_, Data Port Tail and Mechanized Pounce): all hits landed at once and then again as a timed
    # series with the total split up. The timed series now only plays its animation; the promised three hits stay.
    # Pounce: 9 hits, 19596 before; 3 hits of 2802, 8406 after. Welding Laser is unchanged (3024). (Part 1 of 3.)
    (
        "sox-attack-damage-twice-1",
        'var t=new U(s).Dc(W.Gu).Rc(1);i&&e.un(i,t),e.on().Vn(ZGt.nJt,i,.2)',
        'e.on().Vn(ZGt.nJt,i,.2)',
        "Two of the three assist attacks deal their whole damage twice.",
    ),
    # Sox, passive A (l_, Data Port Tail and Mechanized Pounce): all hits landed at once and then again as a timed
    # series with the total split up. The timed series now only plays its animation; the promised three hits stay.
    # Pounce: 9 hits, 19596 before; 3 hits of 2802, 8406 after. Welding Laser is unchanged (3024). (Part 2 of 3.)
    (
        "sox-attack-damage-twice-2",
        'e.on().Vn(ZGt.wJt,r,.3);var t=new U(s).Dc(W.Gu).Rc(1);r&&e.un(r,t)}',
        'e.on().Vn(ZGt.wJt,r,.3)}',
        "Two of the three assist attacks deal their whole damage twice.",
    ),
    # Sox, passive A (l_, Data Port Tail and Mechanized Pounce): all hits landed at once and then again as a timed
    # series with the total split up. The timed series now only plays its animation; the promised three hits stay.
    # Pounce: 9 hits, 19596 before; 3 hits of 2802, 8406 after. Welding Laser is unchanged (3024). (Part 3 of 3.)
    (
        "sox-attack-damage-twice-3",
        'e.on().Vn(ZGt.lJt,r,.3);var t=new U(s).Dc(W.Gu).Rc(1);r&&e.un(r,t)}',
        'e.on().Vn(ZGt.lJt,r,.3)}',
        "Two of the three assist attacks deal their whole damage twice.",
    ),
    # Sox, passive A (Data Port Tail): the steal only had its gaining half. The opponent now loses the same amount of
    # Magic from one random ability, as with other Magic steals. Opponent charges 0/4/6 stayed 0/4/6 before, 0/3/6
    # after. The other attacks take none.
    (
        "sox-steal-magic",
        'e.on().N2(e.Nt().fn,e.OGt)',
        'e.on().N2(e.Nt().fn,e.OGt),i&&e.ri(i,new MFt(!1,e.OGt,!0))',
        "Sox gains the stolen Magic but the opponent loses none.",
    ),
    # Sox, passive B (x_, Empathy Chip): the extra heal was given to Sox himself. It now goes to the teammate who
    # receives the rest of the effect. Teammate +5605 and Sox +4051 before; teammate +9656 and Sox 0 after.
    (
        "sox-heal-receiving-teammate",
        'c.Mn(c.on(),c.SJt)',
        'c.Mn(n,c.SJt)',
        "The additional Health goes to Sox instead of the teammate.",
    ),
    # Sulley
    # mU called un(i,n) twice with the full damage. Measured: 2.00 x (row x offense - defense) at levels 1 and 5, now
    # 1.00 x. Whether the opponent already had Fear is now read before the single hit; Fear and Offense Down work as
    # before.
    (
        "sulley-top-scarer-single-hit",
        'n=new U(u).Dc(W.d5).Jc();r.un(i,n).r5&&i.e2(yw)&&0<r.Iz&&(t=r.on())instanceof EU&&t.IOn(i,r.Iz,r.zOn,r.Iz),r.on().x2(r.OOn)&&(t=new yw(r.jOn),n.Kc(r.on(),t)),r.un(i,n),',
        'n=new U(u).Dc(W.d5).Jc(),s=i.e2(yw);r.on().x2(r.OOn)&&(t=new yw(r.jOn),n.Kc(r.on(),t)),r.un(i,n).r5&&s&&0<r.Iz&&(t=r.on())instanceof EU&&t.IOn(i,r.Iz,r.zOn,r.Iz),',
        "The damage was dealt twice to every opponent: once to look for Fear and once more to inflict it.",
    ),
    # EU.Vct was only ever reset. Measured at level 5 for three opponents: 20% / 40% / 50% Shield. Now 20% / 29% / 38%
    # with the roll won (30% chance, 9% each), 20% / 20% / 20% with it lost or at level 1. The bonus also respects the
    # 50% cap; the next turn starts again with the full Shield.
    (
        "sulley-additional-fear-shield",
        '&&this.Vct&&0<this._On&&(s=this._On*this.Zr().z,',
        '&&(this.Vct||(this.Vct=!0,!1))&&0<this._On&&0<(s=Math.min(this._On*this.Zr().z,this.kOn*this.Zr().z-this.r2(function(t){return t instanceof w2}).reduce(function(t,n){return t+n.a0()},0)))&&(',
        "The flag for \"already happened this turn\" was never set, so every Fear gave the full Shield and the smaller bonus Shield never came.",
    ),
    # Sven
    # Class BA: the three assist rows were read with G5(u$), slot 2 (Table Scraps); the assist passive is slot 3.
    # Measured with slot 2 at level 5 and slot 3 at level 1: assist 30%, Offense Up 60% before; now 20% and none. The
    # other way round 20% and none before, now 30% and 60% for 2 turns. With equal levels nothing changes.
    (
        "sven-assist-own-level",
        't.Bti=ODt.Ati(t.G5(t.u$),t),t.Dti=ODt.Tti(t.G5(t.u$),t),t.Oti=ODt.Pti(t.G5(t.u$),t)',
        't.Bti=ODt.Ati(t.G5(3),t),t.Dti=ODt.Tti(t.G5(3),t),t.Oti=ODt.Pti(t.G5(3),t)',
        "The assist passive used the level of the other passive (Table Scraps) and never its own level.",
    ),
    # Syndrome
    # Class YF: splice without a count removed the picked teammate and all behind it. Measured with two Tech teammates
    # and the first one picked: only one gained 20% Speed Meter, now both. Picking the last one first already worked
    # and is unchanged.
    (
        "syndrome-speed-two-tech",
        'u.on().Vn(wJt.pW,i,0),t.splice(t.indexOf(i)),0==t.length',
        'u.on().Vn(wJt.pW,i,0),t.splice(t.indexOf(i),1),0==t.length',
        "After the first Tech teammate all teammates behind it in the list were thrown away too, so often only one gained Speed Meter.",
    ),
    # Class ZF.z6 (start of battle) had no test for the Villain tag X.W3; the second part of the same leader ability,
    # W0, has it. Measured: Baymax (no Villain) had the bonus, now not; Syndrome and Maleficent keep it.
    (
        "syndrome-leader-villains-start",
        'n[t].ui(this.Z6,new $F(',
        'n[t].O2(X.W3)&&n[t].ui(this.Z6,new $F(',
        "The leader crit chance bonus was given to every teammate and not only to Villains.",
    ),
    # Class ZF.O0 (a unit that joins later) had no test for the Villain tag either. Measured by letting each teammate
    # join again: Baymax got the bonus, now not; Syndrome and Maleficent do.
    (
        "syndrome-leader-villains-joining",
        't.mt(this.Z6)&&t.ui(this.Z6,new $F(',
        't.mt(this.Z6)&&t.O2(X.W3)&&t.ui(this.Z6,new $F(',
        "The leader crit chance bonus was given to every teammate that joins and not only to Villains.",
    ),
    # The Horned King
    # ud.Tt made CFt(target, undefined), which purges all. Measured with 3 Helpful effects: 0 left, now 2; without the
    # roll 3 before and after.
    (
        "horned-king-cauldron-purge-one",
        'i=new CFt(u,void 0)',
        'i=new CFt(u,1)',
        "The Black Cauldron purged every Helpful effect, because the number was passed as undefined.",
    ),
    # tE was created for the king alone. xjt, which registers every summon, now also gives it to the Black Cauldron
    # and the Cauldron Born from level 4; it ends with the cauldron. Measured, Cauldron Born against 1,000,000 max
    # Health: 6,242 damage, now 86,242 (+8%); level 3 unchanged. The cauldron loses the bonus before the damage its
    # defeat does to the king (19.7% of his Health before and after). The level (4) is a literal taken from the
    # description: no row holds it.
    (
        "horned-king-summons-bonus-1",
        't&&-1==this.ajt.indexOf(t)&&this.ajt.push(t)}',
        'var n=this,i=this.Nt(this.u$);t&&-1==this.ajt.indexOf(t)&&this.ajt.push(t),i&&!i.Kt()&&4<=i.cv&&this.ajt.forEach(function(t){t.Kr()&&!t.e2(tE)&&t.ui(n,new tE(0,n.ejt,n.fjt,n.cjt),!1)})}',
        "The bonus of the passive was only ever given to the Horned King, never to his summons.",
    ),
    # tE was created for the king alone. xjt, which registers every summon, now also gives it to the Black Cauldron
    # and the Cauldron Born from level 4; it ends with the cauldron. Measured, Cauldron Born against 1,000,000 max
    # Health: 6,242 damage, now 86,242 (+8%); level 3 unchanged. The cauldron loses the bonus before the damage its
    # defeat does to the king (19.7% of his Health before and after). The level (4) is a literal taken from the
    # description: no row holds it. The cauldron takes the bonus off its whole team when it falls, since a dead king
    # would not.
    (
        "horned-king-summons-bonus-3",
        'u.prototype.Bu=function(){for(var t=0,n=this.vt.ud(this,!1,!1);t<n.length;t++){var i=n[t];i instanceof $k&&this.jh(',
        'u.prototype.Bu=function(){[this].concat(this.vt.ud(this,!1,!0,!0)).forEach(function(t){t.c2(function(t){return t instanceof tE})});for(var t=0,n=this.vt.ud(this,!1,!1);t<n.length;t++){var i=n[t];i instanceof $k&&this.jh(',
        "The bonus of the passive was only ever given to the Horned King, never to his summons.",
    ),
    # Belongs to horned-king-summons-bonus-1: the summons' share of the drain is 0. Measured: heal events on the
    # cauldron 1 before, 0 after; the king's own 15% is unchanged.
    (
        "horned-king-summons-bonus-4",
        'u instanceof rd&&n.Rh(u,new Wo(t.gk*this.ojt))',
        'u instanceof rd&&0<this.ojt&&n.Rh(u,new Wo(t.gk*this.ojt))',
        "Every heal of a summon sent a heal of 0 to the Black Cauldron.",
    ),
    # The Manticore
    # rC.Wxn built the damage of the target before it worked out the Charged bonus. Measured at level 5 with 1/3/5
    # Charged: adjacent 125/175/225%, target 100% always; now the target gets the same shares. 0 Charged unchanged.
    (
        "manticore-charged-target-damage",
        'i=new U(i).Dc(W.Gu).Jc(),u=v.on(),s=',
        'i=new U(i*(1+v.on().r2(function(t){return t instanceof it}).length*v.Txn)).Dc(W.Gu).Jc(),u=v.on(),s=',
        "The Charged bonus was added only to the damage of adjacent opponents, never to the target.",
    ),
    # The Queen Of Hearts
    # Class kd: Kn(t,n,[1],true) returns n units with the main target among them; Judy and Tinker Bell add 1 for it.
    # Measured with 2 other opponents in reach and a row of 2 - 3: 1 chained on the low rolls before, 2 on all rolls
    # now. At levels 1-3 a low roll did not chain at all.
    (
        "queen-of-hearts-chain-count",
        '+this.g$.Uct,n=this.Kn(',
        '+this.g$.Uct+1,n=this.Kn(',
        "The number of chained opponents counted the main target too, so one opponent too few was hit.",
    ),
    # Tiana
    # Tiana, special A (uy): the pot was healed with the row meant for its own turn start. It now recovers its full
    # Health. Pot at 1 Health: 22% before, 100% after.
    (
        "tiana-pot-full-health",
        't=new Wo(l.g$.dtt),',
        't=new Wo(l.Kyn.Zr().z),',
        "The pot gets a small heal although it should recover all missing Health.",
    ),
    # Tiana, special A (uy): the chance row was only tested for being above 0. Princess teammates still always assist;
    # the others now roll the chance (50% at level 5). Roll lost: 3 assists before, only the Princess after. Roll won:
    # 3 in both.
    (
        "tiana-assist-chance",
        '(w=w[tt.Mx(w.length)])&&d.y2(l.context,w)',
        '(w=w[tt.Mx(w.length)])&&(d.O2(X.jF)||l.on().x2(l.g$.$yn))&&d.y2(l.context,w)',
        "The assist chance is never rolled, everybody always assists.",
    ),
    # Tigger
    # Vd.Tt used the absolute difference times 100 against a cap of 1. With tigger-basic-speed-bonus. Measured against
    # a target twice as fast: 2.02 x offense before, 2.00 after; equal speed 2.00 both.
    (
        "tigger-basic-speed-lead",
        'Math.abs(this._5t.Zr().au-n.Zr().au)/this._5t.Zr().au*100)',
        '(this._5t.Zr().au-n.Zr().au)/this._5t.Zr().au)',
        "A slower Tigger got the speed bonus too, and the lead was in percent while its cap is a share.",
    ),
    # Vd.Tt: the capped lead is a share now (see tigger-basic-speed-lead), so it is no longer divided by 100. Measured
    # at a lead of 20%: 2.02 x offense before, 2.40 after; at 67%: 2.02 before, 3.33 after.
    (
        "tigger-basic-speed-bonus",
        'this.M5t*t/100',
        'this.M5t*t',
        "The speed bonus of up to 100% was divided by 100 and never passed 1%.",
    ),
    # md.m5 took the smaller of the cap and the chance (25%) as the number to add and never looked at the Evade
    # already held. Measured over 6 Harmful effects: 1,2,3,4,5,6 Evade before; 1,2,3,3,3,3 after.
    (
        "tigger-evasion-cap",
        'for(var n=WTt.e5t(t.cv,this),r=i<n?i:n,u=0',
        'for(var n=WTt.f5t(t.cv,this),r=Math.min(n,i-this.r2(function(t){return t instanceof nt}).length),u=0',
        "The maximum of 3 Evasion was read but compared with the chance row.",
    ),
    # Tinker Bell
    # Class Ww, loop over the other shielded teammates: the shield goes to the loop unit a, the Cleanse went to s (the
    # one adjacent teammate). Measured with the Club Conquest rule on and two harmful effects each: Oceanic teammates
    # that are not the target kept 2; without an adjacent teammate s is undefined and the ability stopped with an
    # error before the third shield. Now each shielded Oceanic teammate loses 1, all get the shield and Peter Pan is
    # recognised as the unit itself. Outside Club Conquest nothing changes (s is the only unit of the loop).
    (
        "tinker-bell-dust-cleanse-each",
        '(c=s instanceof IU?new p8(0,!0,100):new p8(0,!0,v.R4t),v.ri(s,c))',
        '(c=a instanceof IU?new p8(0,!0,100):new p8(0,!0,v.R4t),v.ri(a,c))',
        "With the Club Conquest shield on the whole team, the Cleanse of every shielded Oceanic teammate went to one adjacent teammate.",
    ),
    # Ursula
    # Uy.Tt passed the hit damage h; the right row stood beside it as an unused statement. Measured: the crit effect
    # dealt 21402 a turn before, 2283 like the two others after; against Shield 27822 before, 2968 after.
    (
        "ursula-crit-continuous-damage",
        'r.g$.Snt;s&&r.g$.fHn;var i=new Z(r.g$.yL,h)',
        'var i=new Z(r.g$.yL,r.g$.Snt*(s?1+r.g$.fHn:1))',
        "The extra Continuous Damage on a crit used the damage of the hit.",
    ),
    # Hy.Tt read the Shield once, from the main target. Measured: only the main target shielded: adjacent 22993
    # before, 17687 after; only an adjacent one shielded: it takes 17687 before, 22993 after; main target unchanged.
    (
        "ursula-adjacent-own-shield",
        'var i=n[t],r=(c.on().k2(PJt.pR,i.Hn(),1,c),c.g$.Ent)',
        'var i=n[t],r=(e=0<i.a0(),c.on().k2(PJt.pR,i.Hn(),1,c),c.g$.Ent)',
        "Adjacent opponents were judged by the Shield of the main target.",
    ),
    # Hy.Tt adds the bonus to every other damage of the move. Uses the Shield read by ursula-adjacent-own-shield.
    # Measured on a shielded adjacent opponent: 1887 a turn before, 2453 (+30%) after; without Shield 1887 both.
    (
        "ursula-adjacent-shield-continuous",
        'var h=new Z(c.g$.yL,c.g$.Snt);',
        'var h=new Z(c.g$.yL,c.g$.Snt*(e?1+c.g$.fHn:1));',
        "The Shield bonus was missing from the Continuous Damage of adjacent opponents.",
    ),
    # Wasabi
    # mF.cQ tested the target anew on each of the five hits, although the text says at the start of the ability.
    # Measured at level 5: a small Shield gave 8354, then 6409 four times (critical because of the Shield, bonus
    # lost); a purged Offense Up gave 4577, then 3511. Now the first hit decides for all five: 8354 x5 and 4577 x5. No
    # effect, or one that stays: unchanged.
    (
        "wasabi-bonus-at-start",
        'i.f2(function(t){return t.Qu()==Q.Wu})&&(t=r.g$.DCi),(i.f2(function(t){return t instanceof J})||0<i.a0())&&(t+=r.g$.TCi)',
        'void 0===r.ZCi&&(r.ZCi=(i.f2(function(t){return t.Qu()==Q.Wu})?r.g$.DCi:0)+(i.f2(function(t){return t instanceof J})||0<i.a0()?r.g$.TCi:0)),t=r.ZCi',
        "The bonus for Helpful effects, Taunt and Shield was tested again on every hit and lost once the effect was gone.",
    ),
    # _F.T0 accepts only Helpful effects, but the Shield (w2) is a neutral one. Measured: Shield from a teammate 0
    # Charged before, 1 now. His own Shield, one from an opponent or another neutral effect: 0 as before.
    (
        "wasabi-charged-from-shield",
        'if(i&&t==this&&n.Qu()==Q.Wu&&i!=this',
        'if(i&&t==this&&(n.Qu()==Q.Wu||n instanceof w2)&&i!=this',
        "A Shield from a teammate gave no Charged.",
    ),
    # Wendy
    # Class pT: for a charmed unit vt.$r() returns its own team, so in Club Conquest Wendy's own Charm was moved to a
    # teammate. The side is now compared directly. Measured: Charm on Wendy ended on Baymax before, on an opponent
    # now. Charm on a teammate went to an opponent before and after; outside Club Conquest it is only removed.
    (
        "wendy-charm-transfer-side",
        'h.C4t&&0<(h=o.vt.$r(o.on(),!0)).length',
        'h.C4t&&0<(h=o.vt.Rn(function(t){return t.lt()!=o.on().lt()})).length',
        "While Wendy is charmed, her list of opponents holds her own teammates, so her own Charm would be passed on to one of them.",
    ),
    # White Rabbit
    # JU.Tt applied the Speed Meter to on() only, while the heal, Haste and Counterattack also go to the adjacent
    # teammates. Measured with Haste: himself 15%, adjacent 0% before; both 15% now. A teammate who is not adjacent,
    # or no Haste: 0%.
    (
        "white-rabbit-adjacent-speed-meter",
        'this.ri(this.on(),new st(t)),',
        'this.Wn(this.on(),!0).forEach(function(n){r.ri(n,new st(t))}),',
        "The Speed Meter went only to the White Rabbit, not to the adjacent teammates.",
    ),
    # KU.Tt drew the random opponents from a list that still held the chosen target. Measured with the draw falling on
    # it: level 5 reached 2 of 3 opponents and slowed the target twice; now 3 of 3, each once.
    (
        "white-rabbit-other-random-opponents",
        'r=f.vt.$r(f.on(),!0),u=0;u<n;u++)',
        'r=f.vt.$r(f.on(),!0).filter(function(t){return t!=l}),u=0;u<n;u++)',
        "The additional random opponents could be the target itself, which then was hit twice.",
    ),
    # Xanatos
    # Gw.S8t: new st(V8t) stood inside if(0<kht), and kht is 0 at level 1. Measured at level 1 when a Gargoyle falls:
    # 0% Speed Meter, now 50%; level 5 unchanged (75%, Tactics on both).
    (
        "xanatos-speed-meter-level-1",
        'this.ui(this,new OFt(this.M8t.kht),!1),this.ui(this,new st(this.M8t.V8t),!1)}this.k8t.source',
        'this.ui(this,new OFt(this.M8t.kht),!1)}this.ui(this,new st(this.M8t.V8t),!1),this.k8t.source',
        "The Speed Meter gain sat inside the test for the Tactics turns, which are 0 at level 1.",
    ),
    # Gw.q0 kept the opponent ability (k8t) only if its target had the tag, and P0 does nothing without k8t. Measured
    # with an attack aimed at another teammate: no Speed Meter, Tactics or counterattack; now 75%, Tactics on both,
    # one counterattack. Without an opponent ability in that turn (e.g. Continuous Damage) nothing happens, as before.
    (
        "xanatos-gargoyle-splash-defeat",
        't.Pn.mt(this)&&t.Pn.O2(X.XX)&&(this.k8t=t)',
        't.Pn.mt(this)&&(this.k8t=t)',
        "The attacker was only remembered when the ability was aimed at a 'Gargoyles' character, so a Gargoyle that fell beside the target started nothing.",
    ),
    # Yokai
    # PS.men read Ent (row {0}); row {4} (hbn) was never read. Measured at level 5: 167.5% of Offense twice before,
    # 167.5% and 127.5% now. This makes him a little weaker, as the text says.
    (
        "yokai-follow-up-damage",
        't=i.g$.Ent,t=new U(t),i.un(n,t)',
        't=i.g$.hbn,t=new U(t),i.un(n,t)',
        "The follow-up attack used the damage row of the first hit.",
    ),
    # PS.Tt rolls lon and then queues i4t, which rolled it again. Measured over 2000 follow-up attacks at level 5:
    # Magic in 8% before, 30.2% now; the row is 30%.
    (
        "yokai-follow-up-magic-chance",
        'i.on().x2(i.g$.lon)&&(t=i.g$.CL',
        '(t=i.g$.CL',
        "The chance to gain Magic was rolled twice in a row.",
    ),
    # Yzma
    # zC.ypn: t+=row instead of t*=1+row. Measured at level 5 (140%): teammate at 20% health healed 9890 before, 23735
    # after; at 90% 9889 both.
    (
        "yzma-low-health-heal",
        't+=r.gpn',
        't*=1+r.gpn',
        "The healing bonus for a target with low health was added as about one point.",
    ),
    # WC: SRt holds the rows of slot 4 (tit) but was read with the level of slot 1 ($nt). With Passive A at level 1
    # and Passive B at level 5 the number of Harmful effects needed was 0. Measured, answers queued after 1, 2, 3 and
    # 4 Harmful effects: 1,2,3,4 before; 0,0,1,2 after. Both at level 5: 0,0,1,2 both. Needs
    # yzma-passive-b-from-level-2, since the row is 0 at level 1.
    (
        "yzma-passive-b-level",
        't.Drt=SRt._L(t.G5(t.$nt),t)',
        't.Drt=SRt._L(t.G5(t.tit),t)',
        "Passive B's rows were read with the level of Passive A.",
    ),
    # WC.T0 compared with a row that is 0 at level 1 without a guard; belongs to yzma-passive-b-level. Measured with
    # Passive A at level 5 and Passive B at level 1, answers queued after 1, 2, 3 and 4 Harmful effects: 0,0,1,2
    # before; 0,0,0,0 after.
    (
        "yzma-passive-b-from-level-2",
        '.length>=this.Drt.vhn&&(',
        '.length>=this.Drt.vhn&&0<this.Drt.vhn&&(',
        "At level 1 Passive B already attacked opponents with Harmful effects, a part that starts at level 2.",
    ),
    # Zeus
    # yD. The callback of Jn gets the opponent the bolt jumps FROM, so SHOCKED on the next one did not count. The roll
    # stays per jump and shocked opponents are now always taken. Measured with a losing roll: shocked neighbour not
    # hit before, hit now; no one shocked: unchanged.
    (
        "zeus-chain-sure-on-shocked",
        'for(var n=o,t=this.Jn(o,t,function(t,n){return n.e2(CD)||Math.random()<=r},!1)',
        'for(var g,n=o,t=this.Jn(o,t,function(){return g=Math.random()<=r,!0},!1,function(t){return g||t.e2(CD)})',
        "the condition tested the opponent the bolt comes from",
    ),
    # Zeus (Shared Status)
    # QRt (CRIT POWER DOWN, shared by every character that inflicts it). It overrode us (offense) with 0 and never ls
    # (crit power), so it did nothing. The value is the 40% of its official text, in the same points as CRIT POWER UP
    # (+1). Measured: crit power 1.94 -> 1.94 before, 1.54 now; crit 95608 -> 75608, normal hits equal. The result
    # stays above 1: the engine replaces a crit factor below 1 by 1.5, so a unit with a base of 1.35 would crit
    # harder.
    (
        "crit-power-down-lowers-crits",
        'r.prototype.us=function(){return F.BV}',
        'r.prototype.ls=function(){var t=this.o0();return t?-Math.min(.4,Math.max(0,t.xn.Df().ao-1.01)):-.4}',
        "the status changed offense by 0 and never crit power",
    ),
)
