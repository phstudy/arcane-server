"""Learned in-battle enemy AI injected into StaticGamedata.battleScript.

Stock battleScript AI presets (AiPlayer subclasses of Mn in factory Mi.q6) sample targets by weighted random and pick
ready non-basic skills uniformly at random. This module injects a deterministic scoring AiPlayer (SmartAi) into the
decompressed battleScript JS and registers it under SMART_AI_ID (9001000000000001).

For every decision the engine asks (spell cast or unit ability), SmartAi evaluates every legal (ability, target) pair
with a linear scoring model over 20 audited combat features and picks the deterministic argmax (zero Math.random when
temperature == 0, so phone and server cas_jit stay in lockstep). When temperature > 0, uniform jitter
`T * (Math.random() - 0.5)` is added before argmax (no Math.exp, avoiding cross-platform libm drift).

The factory, base class, and helper identifiers are located by structure; if a gamedata's battleScript does not match
v29's expected layout, `inject_smart_ai` raises `RuntimeError` (called at server startup, not at the first battle).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from functools import cache
from pathlib import Path

from arcane_server import battle_script

SMART_AI_ID = 9001000000000001         # replaces En (PvP / KOTH / Club War / default; pool_mode=0: fg==0)
SMART_AI_PVE_ID = 9001000000000002     # replaces li / oi (Campaign / Events / Dungeon; pool_mode=1: all skills)
SMART_AI_EXP_ID = 9001000000000003     # replaces Jn (Club Expedition; pool_mode=2: prefer fg!=0)

FEATURE_NAMES: tuple[str, ...] = (
    "is_special",           # 0: non-basic unit ability (a.dn != Ut.Eu)
    "is_spell",             # 1: player spell (Kv)
    "is_untargeted",        # 2: untargeted / AoE / team-wide / ground spell
    "has_ai_tag",           # 3: explicit battleScript AI tag (xv/Hv/Cv/Bv/Iv)
    "is_target_enemy",      # 4: enemy target (or untargeted offensive)
    "is_target_ally",       # 5: ally target
    "enemy_missing_hp",     # 6: (1 - target.s2()) on enemy target (or avg enemy missing HP)
    "enemy_missing_hp_sq",  # 7: enemy_missing_hp^2 (focus fire on low HP)
    "can_kill_this_hit",    # 8: target effective HP <= calibrated damage estimate
    "overkill_waste",       # 9: special used on enemy below 20% HP
    "target_is_support",    # 10: enemy target has UNIT_CATEGORY_SUPPORT (includes healers)
    "target_is_offense",    # 11: enemy target has UNIT_CATEGORY_OFFENSE
    "target_is_defense",    # 12: enemy target has UNIT_CATEGORY_DEFENSE
    "target_status_mult",   # 13: min(2, Lit.mv(target)) (0 for stealth/invuln/evade, 1.5 for exposed)
    "target_has_shield",    # 14: min(1, target.a0() / target.Zr().z) on enemy target
    "target_is_cc",         # 15: enemy target already stunned/silenced/charmed
    "target_buffs_norm",    # 16: min(1, enemy_buffs/3) on enemy or min(1, ally_debuffs/3) on ally
    "ally_missing_hp",      # 17: (1 - target.s2()) on ally target, or (1 - min_ally_hp) on untargeted heal
    "ally_healthy_waste",   # 18: heal or ally-targeted special when target/min_ally HP > 85%
    "special_x_enemy_frac", # 19: is_special * (alive_enemies / (alive_enemies + alive_allies))
)
NUM_FEATURES = len(FEATURE_NAMES)
NUM_WEIGHTS = NUM_FEATURES + 1  # last weight is the minimum score threshold to cast a spell

# An ability's effect profile (measured over many battles): what using it did on average, from the decision to
# the end of the caster's turn. Health and shield are fractions of each unit's maximum health.
PROFILE_FIELDS: tuple[str, ...] = (
    "target_health", "other_enemies_health_lost", "enemies_hit", "allies_health_gained", "allies_shield_gained",
    "enemy_debuffs_added", "enemy_buffs_removed", "ally_buffs_added", "ally_debuffs_removed",
    "enemies_crowd_controlled", "enemies_killed", "caster_health", "summons")

# What a decision's options are described by for a learned model (ImitAi, and the lookahead's recorded decisions it was
# trained on): SmartAi's features, then the decision's context. An option is a legal
# (ability, target) pair, a spell with its target, or (spells) casting none: all 0 but is_none.
OPTION_FEATURES: tuple[str, ...] = (*FEATURE_NAMES, "caster_hp", "allies_alive_5", "enemies_alive_5", "min_ally_hp",
                                    "mean_enemy_missing_hp", "is_basic", "is_none",
                                    # turn order and timing (unit.L7(): time until its turn, from its speed meter V3
                                    # and speed Zr().au; an ability's charge Y6 against its cost zt.qr)
                                    "target_offense_rel",    # enemy target's offense / the highest enemy offense
                                    "target_acts_before_me",  # enemy target's turn comes before my next one
                                    "target_turn_rank",      # enemy target: 1 acts first of the enemies, 0 last
                                    "damage_frac",           # damage estimate / enemy target's health + shield (max 1)
                                    "other_specials_ready",  # the caster's other ready specials / 2
                                    "special_soon",          # a not-ready special of the caster: 1 - its missing charge / 3
                                    "enemies_before_me_5",   # enemies whose turn comes before my next one / 5
                                    # what the ability does: its effect profile (measured;
                                    # PROFILE_FIELDS), then the profile against the board
                                    *(f"profile_{f}" for f in PROFILE_FIELDS),
                                    "profile_kills_target",  # its target damage >= the enemy target's health
                                    "profile_damage_frac",   # its target damage / the enemy target's health (max 1)
                                    "profile_heal_used",     # its heal, at most the health the allies miss
                                    "profile_splash_value",  # its damage to other enemies x the other enemies alive / 4
                                    "profile_cc_on_threat",  # its crowd control x the target's offense
                                    "profile_dispel_value",  # its enemy buffs removed x the enemy target's buffs
                                    "profile_cleanse_value")  # its ally debuffs removed x the ally target's debuffs
# Models trained before a feature was added read the features in front of it (imit_pick_js: the first len(mean)).
SPECIAL_TYPE = 3  # the script's ability type enum (Ut.Su), the same value as the bootstrap's ability_type SPECIAL
IMIT_AI_ID = 9001000000000010  # a model over OPTION_FEATURES, En's skill pool
IMIT_AI_PVE_ID = 9001000000000011  # the same model over li / oi's skill pool (every unit ability: PvE enemies)
# ImitAi's model: trained on the lookahead's decisions (its strength: config.ai_level)
IMIT_MODEL = Path(__file__).parent / "battle_server" / "imit_model.json"


@cache
def imit_model() -> dict:
    return json.loads(IMIT_MODEL.read_text(encoding="utf-8"))["model"]

# Initial prior before CMA-ES training (will be replaced by trained weights).
DEFAULT_WEIGHTS: tuple[float, ...] = (
    2.5,   # 0: is_special
    2.0,   # 1: is_spell
    0.8,   # 2: is_untargeted
    0.8,   # 3: has_ai_tag
    0.3,   # 4: is_target_enemy
    0.4,   # 5: is_target_ally
    2.0,   # 6: enemy_missing_hp
    3.0,   # 7: enemy_missing_hp_sq
    2.5,   # 8: can_kill_this_hit
    -1.0,  # 9: overkill_waste
    1.5,   # 10: target_is_support
    0.9,   # 11: target_is_offense
    -0.8,  # 12: target_is_defense
    1.5,   # 13: target_status_mult
    -0.5,  # 14: target_has_shield
    -0.6,  # 15: target_is_cc
    0.8,   # 16: target_buffs_norm
    3.5,   # 17: ally_missing_hp
    -3.5,  # 18: ally_healthy_waste
    0.8,   # 19: special_x_enemy_frac
    0.0,   # 20: spell_threshold
)

# Simple hand-written focus-fire bot for the training opponent league (A4):
# always picks lowest-HP non-stealthed enemy, heals if ally < 60%, otherwise random special.
FOCUS_BOT_ID = 9001000000000099


decompress_script = battle_script.decode
compress_script = battle_script.encode


def _locate_symbols(js: str) -> dict[str, str | int]:
    """Locate the AI factory, base class, and helper symbols in battleScript by structure."""
    m_case = re.search(
        r"case\s+(?:0x5e708e7a6cd6b|1661400315776363):([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)\(new\s+([A-Za-z0-9_$]+)\)",
        js,
    )
    if not m_case:
        raise RuntimeError("battleScript AI factory case for autobattleDefaultAiPlayer (1661400315776363) not found")
    var_n, add_method, default_ai_cls = m_case.group(1), m_case.group(2), m_case.group(3)
    factory_start = js.rfind("=function(){function ", 0, m_case.start())
    if factory_start < 0:
        raise RuntimeError("battleScript AI factory wrapper not found")
    comma_pos = max(js.rfind(",", 0, factory_start), js.rfind(";", 0, factory_start))
    if comma_pos < 0:
        raise RuntimeError("battleScript AI factory declaration boundary not found")

    m_en = re.search(
        rf"[,;]{re.escape(default_ai_cls)}=function\(n\)\{{.*?return\s+([A-Za-z0-9_$]+)\(t,n\).*?"
        rf"([A-Za-z0-9_$]+\.[A-Za-z0-9_$]+)\?.*?t\}}\(([A-Za-z0-9_$]+)\)",
        js[:comma_pos],
    )
    if not m_en:
        raise RuntimeError(f"battleScript default AI class {default_ai_cls} structure not found")
    extends_fn, basic_const, base_cls = m_en.group(1), m_en.group(2), m_en.group(3)

    m_mn = re.search(
        rf"[,;]{re.escape(base_cls)}=function\(\)\{{.*?([A-Za-z0-9_$]+)\.mv\(t\).*?"
        rf"t\.O2\(([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)\)\?.*?"
        rf"!t\.O2\(([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)\)&&t\.O2\(([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)\)",
        js[:comma_pos],
    )
    if not m_mn:
        raise RuntimeError(f"battleScript base AI class {base_cls} structure not found")
    lit_cls = m_mn.group(1)
    cat_cls = m_mn.group(2)
    offense_cat, defense_cat, support_cat = m_mn.group(3), m_mn.group(5), m_mn.group(7)

    m_pol = re.search(r"t\.Qu\(\)==([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)", js[:comma_pos])
    if not m_pol:
        raise RuntimeError("battleScript effect polarity enum (Q.Ju) not found in AI region")
    q_cls, debuff_prop = m_pol.group(1), m_pol.group(2)
    m_qdef = re.search(rf"[,;]{re.escape(q_cls)}=function\(\)\{{function t\(\)\{{\}}return[^}}]*t\.([A-Za-z0-9_$]+)=1",
                       js[:comma_pos])
    if not m_qdef:
        raise RuntimeError(f"battleScript buff polarity property on {q_cls} not found")
    buff_prop = m_qdef.group(1)

    return {
        "insert_class_at": comma_pos,
        "insert_case_at": m_case.start(),
        "var_n": var_n,
        "add_method": add_method,
        "default_ai_cls": default_ai_cls,
        "extends_fn": extends_fn,
        "basic_const": basic_const,
        "base_cls": base_cls,
        "lit_cls": lit_cls,
        "cat_cls": cat_cls,
        "offense_cat": offense_cat,
        "defense_cat": defense_cat,
        "support_cat": support_cat,
        "q_cls": q_cls,
        "buff_prop": buff_prop,
        "debuff_prop": debuff_prop,
    }


def _smart_ai_js(
    sym: dict[str, str | int],
    class_name: str,
    weights: Sequence[float],
    *,
    pool_mode: int = 0,
    temperature: float = 0.0,
    ablation: str = "both",
    dmg_scale: float = 9.7,  # calibrated: actual damage was 4.05x the 2.4 estimate (audit_features.py, r=0.59)
) -> str:
    """Build ES5 JS for a SmartAi subclass of Mn.

    pool_mode: 0 = En (fg==0), 1 = li/oi (all skills), 2 = Jn (prefer fg!=0).
    ablation: "both" (normal), "target_only" (stock En skill choice + SmartAi target),
              "ability_only" (SmartAi skill choice + stock Mn weighted-random target).
    temperature: 0.0 = pure deterministic argmax (zero Math.random calls); >0 adds T*(Math.random()-0.5).
    """
    if len(weights) != NUM_WEIGHTS:
        raise ValueError(f"expected {NUM_WEIGHTS} weights, got {len(weights)}")
    w_js = ",".join(f"{float(w):.5g}" for w in weights)
    ext = sym["extends_fn"]
    base = sym["base_cls"]
    basic = sym["basic_const"]
    lit = sym["lit_cls"]
    cat = sym["cat_cls"]
    off_c, def_c, sup_c = sym["offense_cat"], sym["defense_cat"], sym["support_cat"]
    q_cls, buff_p, debuff_p = sym["q_cls"], sym["buff_prop"], sym["debuff_prop"]
    temp_f = float(temperature)
    dmg_f = float(dmg_scale)

    # Ability pool builder per preset rule (amendment §2)
    if pool_mode == 0:
        yv_pool = "var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){var a=u.Nt(+k);if(a&&0==a.fg)abs.push(a)}"
    elif pool_mode == 1:
        yv_pool = "var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){var a=u.Nt(+k);if(a)abs.push(a)}"
    else:  # pool_mode == 2 (Jn: prefer fg != 0)
        yv_pool = (
            "var abs=[],hi=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){var a=u.Nt(+k);"
            "if(a){if(0!=a.fg){if(a.cx&&u.q5(a.fn))hi.push(a)}else abs.push(a)}}"
            "if(hi.length>0)abs=hi;"
        )

    jitter_js = f"+({temp_f:.5g}*(Math.random()-0.5))" if temp_f > 0.0 else ""

    # Pure function of current board (no cross-turn memory; _bu/_ba/_bt only pass Yv/Kv -> immediate wv)
    body = (
        f",{class_name}=function(n){{"
        f"function t(){{"
        f"var e=null!==n&&n.apply(this,arguments)||this;"
        f"e._w=[{w_js}];e._bt=void 0;e._ba=void 0;e._bu=void 0;return e}}"
        f"return {ext}(t,n),"
        f"t.prototype._st=function(tm){{"
        f"var mn=1,ac=0,ec=0,em=0;"
        f"this.vt.y4(function(u){{"
        f"if(!u||!u.Kr||!u.Kr()||!u.s2)return;"
        f"if(u.lt()==tm){{var h=u.s2();if(h<mn)mn=h;ac++}}else{{ec++;em+=(1-u.s2())}}"
        f"}});"
        f"return{{mn:mn,ac:ac,ec:ec,em:ec>0?em/ec:0}}"
        f"}},"
        f"t.prototype._cnt=function(u,p){{"
        f"if(!u||!u.r2)return 0;"
        f"return u.r2(function(e){{return e&&e.Qu&&e.Qu()==p}}).length"
        f"}},"
        f"t.prototype._fv=function(c,a,tg,sp,st,needsT){{"
        f"var tm=c.lt(),isSp=(!sp&&a.dn!={basic})?1:0,isSpl=sp?1:0,isUnt=needsT?0:1;"
        f"var isH=this.xv(c,a)?1:0;"
        f"var hasTag=(isH||this.Hv(c,a)||this.Cv(c,a)||this.Bv(c,a)||this.Iv(c,a))?1:0;"
        f"var isE=0,isA=0,mh=0,mh2=0,ck=0,ov=0,tS=0,tO=0,tD=0,sm=0,sh=0,stnd=0,bn=0,amh=0,ahw=0;"
        f"if(tg&&tg.lt){{"
        f"if(tg.lt()!=tm){{"
        f"isE=1;var hp=tg.s2?tg.s2():1;mh=1-hp;mh2=mh*mh;"
        f"var q=tg.Zr?tg.Zr():tg.qu,cq=c.Zr?c.Zr():c.qu;"
        f"if(q){{"
        f"var ehp=(tg.u2?tg.u2():(tg.hp||0))+(tg.a0?tg.a0():(tg.wh||0));"
        f"var atk=(cq&&cq.as)?cq.as:100;"
        f"var ed={dmg_f:.4g}*atk*(isSp?1.6:1)*(1000/(1000+Math.max(0,q.ap||0)));"
        f"ck=ehp<=ed?1:0;ov=(isSp&&hp<0.20)?1:0;"
        f"sh=Math.min(1,(tg.a0?tg.a0():(tg.wh||0))/Math.max(1,q.z||1));"
        f"stnd=(q.tf||q.nf||q.rf)?1:0"
        f"}}"
        f"if(tg.O2){{"
        f"tS=tg.O2({cat}.{sup_c})?1:0;"
        f"tO=tg.O2({cat}.{off_c})?1:0;"
        f"tD=tg.O2({cat}.{def_c})?1:0"
        f"}}"
        f"sm=tg.e2?Math.min(2,{lit}.mv(tg)):1;"
        f"bn=Math.min(1,this._cnt(tg,{q_cls}.{buff_p})/3)"
        f"}}else{{"
        f"isA=1;var ahp=tg.s2?tg.s2():1;amh=1-ahp;"
        f"if(isH||isSp)ahw=ahp>0.85?1:0;"
        f"bn=Math.min(1,this._cnt(tg,{q_cls}.{debuff_p})/3)"
        f"}}"
        f"}}else if(!isH){{"
        f"isE=1;mh=st.em;mh2=mh*mh;sm=1"
        f"}}"
        f"if(isH&&!isA){{amh=1-st.mn;ahw=st.mn>0.85?1:0}}"
        f"var spEf=isSp*(st.ec/Math.max(1,st.ec+st.ac));"
        f"return[isSp,isSpl,isUnt,hasTag,isE,isA,mh,mh2,ck,ov,tS,tO,tD,sm,sh,stnd,bn,amh,ahw,spEf]"
        f"}},"
        # the score: the weights over _fv's features, summed in feature order
        f"t.prototype._sc=function(c,a,tg,sp,st,needsT){{"
        f"var w=this._w,f=this._fv(c,a,tg,sp,st,needsT),s=w[0]*f[0];"
        f"for(var i=1;i<{NUM_FEATURES};i++)s+=w[i]*f[i];"
        f"return s{jitter_js}"
        f"}},"
        # the options of a decision (as _pk walks them) and their OPTION_FEATURES
        f"t.prototype._opts=function(c,abs,sp){{var o=[];"
        f"for(var i=0;i<abs.length;i++){{var a=abs[i];if(!a||!a.cx||!c.q5(a.fn))continue;"
        f"var isJr=typeof a.Jr==='function'&&a.Jr();var needsT=sp?!isJr:!!(a.dg||a.de||a.df);"
        f"if(needsT){{var tg=this.lv(c,a);for(var j=0;j<tg.length;j++)o.push([a,tg[j],!0])}}"
        f"else o.push([a,void 0,!1])}}"
        f"return o}},"
        # the turn-order context of a decision: alive enemies by time until their turn, my next turn's time, my
        # abilities' charge (no state change, no Math.random). The speed meter (L7, N7) and the abilities' charge (y3)
        # are the unit's own (`xn` of the battle's unit wrapper, which does not forward them).
        f"t.prototype._tc=function(c){{"
        f"var tm=c.lt(),en=[],mx=1,cx=c.xn||c,miss=0;"
        f"this.vt.y4(function(u){{var x=u&&(u.xn||u);if(u&&u.Kr&&u.Kr()&&u.lt&&u.lt()==tm&&u.s2)miss+=1-u.s2();"
        f"if(u&&u.Kr&&u.Kr()&&u.lt&&u.lt()!=tm&&x.L7){{en.push(u);"
        f"var q=u.Zr?u.Zr():null;if(q&&q.as>mx)mx=q.as}}}});"
        f"var my=cx.N7?1/Math.max(1e-6,cx.N7()):1,eb=0;"
        f"for(var i=0;i<en.length;i++)if((en[i].xn||en[i]).L7()<my)eb++;"
        f"var rd=[],soon=0;if(cx.y3)for(var j=0;j<cx.y3.length;j++){{var r=cx.y3[j];if(!r||!r.zt||r.zt.dn!={SPECIAL_TYPE}||r.K3)continue;"
        f"if(r.i7())rd.push(r.zt.fn);else soon=Math.max(soon,1-Math.min(3,r.zt.qr-r.Y6)/3)}}"
        f"return{{en:en,mx:mx,my:my,eb:eb,rd:rd,soon:soon,miss:miss}}}},"
        # the ability's effect profile (the script's _PROF table, by caster unit id and ability slot; zeros for an
        # ability it lacks) and the profile against the board: b is the option's features so far
        f"t.prototype._pfx=function(c,a,tg,sp,b,tc){{"
        f"var p=sp?null:(typeof _PROF!=='undefined'?_PROF[(c.zt?c.zt.ae:0)+':'+a.fn]:null);"
        f"if(!p){{p=[];for(var z=0;z<{len(PROFILE_FIELDS)};z++)p.push(0)}}"
        f"var th=(tg&&tg.s2)?tg.s2():1,en=!!(tg&&tg.lt&&tg.lt()!=c.lt()),al=!!(tg&&tg.lt&&!en);"
        f"var kill=en&&-p[0]>=th?1:0,dfr=en?Math.min(1,-p[0]/Math.max(0.01,th)):0;"
        f"var heal=al?Math.min(Math.max(0,p[0]),1-th):Math.min(p[3],tc.miss);"
        f"return p.concat([kill,dfr,heal,p[1]*Math.max(0,tc.en.length-1)/4,p[9]*b[27],en?p[6]*b[16]:0,al?p[8]*b[16]:0])}},"
        f"t.prototype._xf=function(c,a,tg,sp,tc){{"
        f"var off=0,bef=0,rk=0,df=0;"
        f"var tx=tg&&(tg.xn||tg);"
        f"if(tg&&tg.lt&&tg.lt()!=c.lt()&&tx.L7){{var q=tg.Zr?tg.Zr():null,cq=c.Zr?c.Zr():null,lt=tx.L7();"
        f"off=q?q.as/tc.mx:0;bef=lt<tc.my?1:0;var later=0;"
        f"for(var i=0;i<tc.en.length;i++)if(tc.en[i]!==tg&&(tc.en[i].xn||tc.en[i]).L7()>lt)later++;"
        f"rk=tc.en.length>1?later/(tc.en.length-1):1;"
        f"if(q){{var ehp=(tg.u2?tg.u2():0)+(tg.a0?tg.a0():0),atk=(cq&&cq.as)?cq.as:100;"
        f"df=Math.min(1,{dmg_f:.4g}*atk*((!sp&&a.dn!={basic})?1.6:1)*(1000/(1000+Math.max(0,q.ap||0)))/Math.max(1,ehp))}}}}"
        f"var ors=0;if(!sp)for(var k=0;k<tc.rd.length;k++)if(tc.rd[k]!=a.fn)ors++;"
        f"return[off,bef,rk,df,Math.min(1,ors/2),tc.soon,tc.eb/5]}},"
        f"t.prototype._feats=function(c,o,sp){{"
        f"var st=this._st(c.lt()),tc=this._tc(c),out=[],fn=[],tt=[],tl=[],ch=c.s2?c.s2():1;"
        f"for(var i=0;i<o.length;i++){{var f=this._fv(c,o[i][0],o[i][1],sp,st,o[i][2]);"
        f"var b=f.concat([ch,st.ac/5,st.ec/5,st.mn,st.em,o[i][0].dn=={basic}?1:0,0],this._xf(c,o[i][0],o[i][1],sp,tc));"
        f"out.push(b.concat(this._pfx(c,o[i][0],o[i][1],sp,b,tc)));fn.push(o[i][0].fn);"
        f"tt.push(o[i][1]&&o[i][1].zt?o[i][1].zt.ae:0);tl.push(o[i][1]&&o[i][1].Bn?o[i][1].Bn():-1)}}"
        f"if(sp){{var z=[],PZ=[];for(var k=0;k<{NUM_FEATURES};k++)z.push(0);"
        f"for(var k2=0;k2<{len(PROFILE_FIELDS) + 7};k2++)PZ.push(0);out.push(z.concat([ch,st.ac/5,st.ec/5,st.mn,st.em,0,1],"
        f"[0,0,0,0,0,tc.soon,tc.eb/5],PZ));"
        f"fn.push(-1);tt.push(0);tl.push(-1)}}"
        # ut / tt: the caster's / each option's target's unit (content) id (0: none); ul / tl: their ids in the battle
        # (the squads' units in slot order: 0-4 one side, 5-9 the other, summons after; -1: none); fn: the ability's slot
        f"return{{f:out,fn:fn,ut:c.zt?c.zt.ae:0,tt:tt,ul:c.Bn?c.Bn():-1,tl:tl}}}},"
        f"t.prototype._pk=function(c,abs,sp){{"
        f"var st=this._st(c.lt()),bestS=-1e9,bestA=void 0,bestT=void 0;"
        f"for(var i=0;i<abs.length;i++){{"
        f"var a=abs[i];if(!a||!a.cx||!c.q5(a.fn))continue;"
        f"var isJr=typeof a.Jr==='function'&&a.Jr();"
        f"var needsT=sp?!isJr:!!(a.dg||a.de||a.df);"
        f"var tgs=needsT?this.lv(c,a):[];"
        f"if(tgs.length>0){{"
        f"for(var j=0;j<tgs.length;j++){{"
        f"var tg=tgs[j],s=this._sc(c,a,tg,sp,st,!0);"
        f"var tId=tg&&tg.Bn?tg.Bn():0,btId=bestT&&bestT.Bn?bestT.Bn():0;"
        f"if(s>bestS||(s===bestS&&(!bestA||a.fn<bestA.fn||(a.fn===bestA.fn&&tId<btId))))"
        f"{{bestS=s;bestA=a;bestT=tg}}"
        f"}}"
        f"}}else if(!needsT||isJr){{"
        f"var s0=this._sc(c,a,void 0,sp,st,!1);"
        f"if(s0>bestS||(s0===bestS&&(!bestA||a.fn<bestA.fn))){{bestS=s0;bestA=a;bestT=void 0}}"
        f"}}"
        f"}}"
        f"if(sp&&bestS<this._w[{NUM_FEATURES}])return void 0;"
        f"this._bu=c;this._ba=bestA;this._bt=bestT;"
        f"return bestA"
        f"}},"
    )

    if ablation == "target_only":
        # Stock En ability/spell selection, SmartAi target selection (wv)
        body += (
            f"t.prototype._stPick=function(c,abs){{"
            f"var hl=[],sp=[],bs=void 0;"
            f"for(var i=0;i<abs.length;i++){{var o=abs[i];"
            f"if(o&&o.dn=={basic})bs=o;"
            f"else if(o&&o.cx&&c.q5(o.fn))(this.xv(c,o)?hl:sp).push(o)}}"
            f"var st=this._st(c.lt()),pool=(hl.length>0&&st.mn<=0.6)?hl:sp;"
            f"return pool.length>0?pool[Math.floor(Math.random()*pool.length)]:(bs||void 0)"
            f"}},"
            f"t.prototype.Kv=function(pl){{"
            f"var abs=[];if(pl&&pl.p8)for(var i=0,r=pl.p8;i<r.length;i++)if(r[i]&&r[i].zt&&r[i].zt.A8)abs.push(r[i].zt.A8);"
            f"return this._stPick(pl,abs)"
            f"}},"
            f"t.prototype.Yv=function(u){{{yv_pool}return this._stPick(u,abs)}},"
        )
    else:
        body += (
            f"t.prototype.Kv=function(pl){{"
            f"var abs=[];if(pl&&pl.p8)for(var i=0,r=pl.p8;i<r.length;i++)if(r[i]&&r[i].zt&&r[i].zt.A8)abs.push(r[i].zt.A8);"
            f"return this._pk(pl,abs,!0)"
            f"}},"
            f"t.prototype.Yv=function(u){{{yv_pool}var res=this._pk(u,abs,!1);if(res)return res;"
            f"for(var i=0;i<abs.length;i++)if(abs[i].dn=={basic})return abs[i];return void 0}},"
        )

    if ablation == "ability_only":
        # SmartAi ability/spell choice, stock Mn weighted-random target choice (wv inherited from Mn)
        body += f"t}}({base})"
    else:
        body += (
            f"t.prototype.wv=function(c,a,tgs,pref){{"
            f"tgs=tgs||this.lv(c,a);"
            f"if(tgs.length===0)return void 0;"
            f"if(pref){{for(var p=0;p<tgs.length;p++)if(tgs[p]===pref)return pref}}"
            f"if(this._bu===c&&this._ba===a&&this._bt){{"
            f"for(var q=0;q<tgs.length;q++)if(tgs[q]===this._bt)return this._bt"
            f"}}"
            f"var st=this._st(c.lt()),bestS=-1e9,bestT=tgs[0];"
            f"for(var j=0;j<tgs.length;j++){{"
            f"var tg=tgs[j],s=this._sc(c,a,tg,!1,st,!0);"
            f"var tId=tg&&tg.Bn?tg.Bn():0,btId=bestT&&bestT.Bn?bestT.Bn():0;"
            f"if(s>bestS||(s===bestS&&tId<btId)){{bestS=s;bestT=tg}}"
            f"}}"
            f"return bestT"
            f"}},t}}({base})"
        )
    return body


def imit_pick_js(model: dict) -> str:
    """A JS expression: the model's pick among a decision's options (imit_scores_js's highest score; trees: their
    own pick). ImitAi decides by it, and the lookahead's tries can play on by it."""
    if model.get("type") == "trees":
        return _trees_pick_js(model)
    return (f"(function(){{var S={imit_scores_js(model)};return function(X){{var s=S(X),best=0;"
            f"for(var i=1;i<s.length;i++)if(s[i]>s[best])best=i;return best}}}})()")


def imit_scores_js(model: dict) -> str:
    """A JS expression: the model's score of each of a decision's options (battle_server/imit_model.json's format: features standardized by
    mean / std, then w.z + b, or one tanh hidden layer W1, b1, w2, b2, plus its learned bias per identity key: the
    caster's ability `a<unit id>:<slot>`, the target hero `t<unit id>`, the target's slot `s<0-6>`), given SmartAi's
    `_feats` of them: an array of scores (imit_pick_js takes the highest; the battle server's planner tries only the
    best few, lookahead.Planner topk). With `id_mod` in the model (id_modulus), a unit id in a key is its remainder
    by it: shorter keys, the same biases (a client's script slot is small)."""
    def arr(v) -> str:
        return "[" + ",".join(f"{float(x):.9g}" for x in v) + "]"

    if model.get("type") == "trees":
        raise ValueError("a trees model picks, it does not score (imit_pick_js)")
    if model["hidden"]:
        score = (f"var h=0,s={float(model['b2'][0]):.9g};for(var a=0;a<{len(model['b1'])};a++){{h=B1[a];"
                 f"for(var b=0;b<z.length;b++)h+=W1[a][b]*z[b];s+=W2[a]*Math.tanh(h)}}return s")
        consts = (f"var W1=[{','.join(arr(r) for r in model['W1'])}],B1={arr(model['b1'])},W2={arr(model['w2'])};")
    else:
        score = f"var s={float(model['b'][0]):.9g};for(var b=0;b<z.length;b++)s+=W[b]*z[b];return s"
        consts = f"var W={arr(model['w'])};"
    if len(model["mean"]) > len(OPTION_FEATURES):
        raise ValueError(f"the model has {len(model['mean'])} inputs, OPTION_FEATURES only {len(OPTION_FEATURES)}")
    mod = model.get("id_mod")
    ids = {_short_key(k, mod): round(float(v), 6) for k, v in (model.get("ids") or {}).items()}
    if len(ids) != len(model.get("ids") or {}):
        raise ValueError(f"id_mod {mod} maps two of the model's keys to one")
    ids = json.dumps(ids, separators=(",", ":"))
    ut, tt = ("(X.ut%" + str(mod) + ")", "(X.tt[i]%" + str(mod) + ")") if mod else ("X.ut", "X.tt[i]")
    return (
        f"(function(){{{consts}var M={arr(model['mean'])},SD={arr(model['std'])},ID={ids};"
        f"function idb(k){{var v=ID[k];return typeof v==='number'?v:0}}"
        f"function sc(f){{var z=[];for(var i=0;i<M.length;i++)z.push((f[i]-M[i])/SD[i]);{score}}}"
        f"return function(X){{var F=X.f,out=[];"
        f"for(var i=0;i<F.length;i++){{var tl=X.tl[i],sl=(tl>=0&&tl<10)?tl%5:(tl>=10?5:6);"
        f"out.push(sc(F[i])+idb('a'+{ut}+':'+X.fn[i])+idb('t'+{tt})+idb('s'+sl))}}"
        f"return out}}}})()"
    )


def id_modulus(unit_ids) -> int:
    """The smallest number by which every one of `unit_ids` (every unit a battle may hold, and 0: no target) has a
    remainder of its own: imit_scores_js's id_mod."""
    ids = sorted({int(u) for u in unit_ids} | {0})
    m = len(ids)
    while len({u % m for u in ids}) != len(ids):
        m += 1
    return m


def _short_key(key: str, mod: int | None) -> str:
    """An identity key (`a<unit id>:<slot>`, `t<unit id>`, `s<slot>`) with its unit id taken modulo `mod`."""
    if not mod or key[0] not in "at":
        return key
    unit, sep, rest = key[1:].partition(":")
    return f"{key[0]}{int(unit) % mod}{sep}{rest}"


def _trees_pick_js(model: dict) -> str:
    """imit_pick_js for a "trees" model (a LightGBM ranker): an option's score
    is the sum of its trees' leaves over its first `features` option features and the codes of its identity keys
    (the caster's ability, the target hero, the target's slot, the caster; -1 for a key the training never saw,
    which no categorical split sends left)."""
    nf = int(model["features"])
    if nf > len(OPTION_FEATURES):
        raise ValueError(f"the model has {nf} inputs, OPTION_FEATURES only {len(OPTION_FEATURES)}")
    trees = json.dumps(model["trees"], separators=(",", ":"))
    cats = json.dumps(model["cats"], separators=(",", ":"))
    return (
        f"(function(){{var T={trees},C={cats},NF={nf};"
        f"function cd(j,k){{var v=C[j][k];return typeof v==='number'?v:-1}}"
        f"function sc(x){{var s=0;for(var i=0;i<T.length;i++){{var t=T[i],n=t.r;"
        f"while(n>=0){{var d=t.n[n],v=x[d[0]];n=(d[2]?d[1].indexOf(v)>=0:v<=d[1])?d[3]:d[4]}}s+=t.l[-n-1]}}return s}}"
        f"return function(X){{var F=X.f,best=0,bs=-1e18;"
        f"for(var i=0;i<F.length;i++){{var tl=X.tl[i],sl=(tl>=0&&tl<10)?tl%5:(tl>=10?5:6);"
        f"var x=F[i].slice(0,NF).concat([cd(0,'a'+X.ut+':'+X.fn[i]),cd(1,'t'+X.tt[i]),cd(2,'s'+sl),cd(3,''+X.ut)]);"
        f"var s=sc(x);if(s>bs){{bs=s;best=i}}}}"
        f"return best}}}})()"
    )


def _imit_ai_js(sym: dict[str, str | int], class_name: str, model: dict) -> str:
    """ImitAi: SmartAi's En preset (_SmartAiP0) choosing by a model over OPTION_FEATURES (imit_pick_js), for the units'
    abilities; spells are stock En's (the model learned abilities only). Deterministic: no Math.random. A scoring
    model's scores are the class's `score` (imit_scores_js; null for trees): a search in the script ranks by them."""
    ext = sym["extends_fn"]
    if model.get("type") == "trees":
        pick = f"var SC=null,PICK={imit_pick_js(model)};"
    else:  # the pick is the highest score (imit_pick_js), the scores shared with the class's `score`
        pick = (f"var SC={imit_scores_js(model)},PICK=function(X){{var s=SC(X),best=0;"
                f"for(var i=1;i<s.length;i++)if(s[i]>s[best])best=i;return best}};")
    return (
        f",{class_name}=function(n){{"
        f"{pick}"
        f"function t(){{return null!==n&&n.apply(this,arguments)||this}}"
        f"return t.score=SC,{ext}(t,n),"
        f"t.prototype._im=function(c,abs,sp){{"
        f"this._bu=void 0;var o=this._opts(c,abs,sp);if(o.length===0&&!sp)return null;"
        f"var best=PICK(this._feats(c,o,sp));"
        f"if(best>=o.length)return{{a:void 0}};"
        f"this._bu=c;this._ba=o[best][0];this._bt=o[best][1];return{{a:o[best][0]}}}},"
        # spells, and every target the model did not pick, by a stock En of the same battle
        f"t.prototype._en=function(){{return this.__en||(this.__en=new {sym['default_ai_cls']})}},"
        f"t.prototype.Kv=function(pl){{this._bu=void 0;return this._en().Kv(pl)}},"
        f"t.prototype.wv=function(c,a,tgs,pref){{"
        f"if(this._bu===c&&this._ba===a&&this._bt){{var l=tgs||this.lv(c,a);"
        f"for(var q=0;q<l.length;q++)if(l[q]===this._bt)return this._bt}}"
        f"var e=this._en();return e.wv.apply(e,arguments)}},"
        # the unit abilities it chooses among: En's pool (fg 0); _ImitAiPve's: every one (li / oi's)
        f"t.prototype._pool=function(u){{"
        f"var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){{var a=u.Nt(+k);if(a&&0==a.fg)abs.push(a)}}return abs}},"
        f"t.prototype.Yv=function(u){{"
        f"var abs=this._pool(u);"
        f"var q=this._im(u,abs,!1);if(q!==null)return q.a;"
        f"for(var j=0;j<abs.length;j++)if(abs[j].dn=={sym['basic_const']})return abs[j];return void 0}},"
        f"t}}(_SmartAiP0)"
    )


# the AIs the PvE enemies the AI levels apply to play (campaign, events, towers, club dungeon): li, oi
PVE_ENEMY_AIS = (4356768517700546, 8724612872728795)


def remap_ais(js: str, ai_ids: Sequence[int], class_name: str) -> str:
    """The script with its AI factory making `class_name` for each of `ai_ids` (its case, by the id in decimal or hex,
    found exactly once: a script laid out otherwise fails here, at startup, not in a battle)."""
    for ai in ai_ids:
        pat = re.compile(rf"case (?:{ai}|{hex(ai)}):([A-Za-z0-9_$]+)\.([A-Za-z0-9_$]+)\(new [A-Za-z0-9_$]+\)")
        found = pat.findall(js)
        if len(found) != 1:
            raise RuntimeError(f"battleScript AI factory: {len(found)} cases for AI {ai}, not one")
        js = pat.sub(lambda m: f"case {ai}:{m.group(1)}.{m.group(2)}(new {class_name})", js)
    return js


def _imit_ai_pve_js(sym: dict[str, str | int]) -> str:
    """_ImitAiPve: ImitAi choosing among every unit ability, li / oi's pool (PvE enemies use abilities En's pool
    leaves out); a search in the script finds it as ImitAi (a subclass)."""
    return (
        f",_ImitAiPve=function(n){{"
        f"function t(){{return null!==n&&n.apply(this,arguments)||this}}"
        f"return {sym['extends_fn']}(t,n),"
        f"t.prototype._pool=function(u){{"
        f"var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){{var a=u.Nt(+k);if(a)abs.push(a)}}return abs}},"
        f"t}}(_ImitAi)"
    )


def _focus_bot_js(sym: dict[str, str | int], class_name: str) -> str:
    """Simple hand-written focus-fire bot for the training opponent league (brief-battleml2 A4)."""
    ext, base, basic, lit = sym["extends_fn"], sym["base_cls"], sym["basic_const"], sym["lit_cls"]
    return (
        f",{class_name}=function(n){{"
        f"function t(){{return null!==n&&n.apply(this,arguments)||this}}"
        f"return {ext}(t,n),"
        f"t.prototype._stPick=function(c,abs){{"
        f"var hl=[],sp=[],bs=void 0;"
        f"for(var i=0;i<abs.length;i++){{var o=abs[i];"
        f"if(o&&o.dn=={basic})bs=o;"
        f"else if(o&&o.cx&&c.q5(o.fn))(this.xv(c,o)?hl:sp).push(o)}}"
        f"var mn=1,tm=c.lt();this.vt.y4(function(u){{if(u&&u.Kr&&u.Kr()&&u.lt()==tm&&u.s2()<mn)mn=u.s2()}});"
        f"var pool=(hl.length>0&&mn<=0.6)?hl:sp;"
        f"return pool.length>0?pool[Math.floor(Math.random()*pool.length)]:(bs||void 0)"
        f"}},"
        f"t.prototype.Kv=function(pl){{"
        f"var abs=[];if(pl&&pl.p8)for(var i=0,r=pl.p8;i<r.length;i++)if(r[i]&&r[i].zt&&r[i].zt.A8)abs.push(r[i].zt.A8);"
        f"return this._stPick(pl,abs)}},"
        f"t.prototype.Yv=function(u){{"
        f"var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){{var a=u.Nt(+k);if(a&&0==a.fg)abs.push(a)}}"
        f"return this._stPick(u,abs)}},"
        f"t.prototype.wv=function(c,a,tgs,pref){{"
        f"tgs=tgs||this.lv(c,a);if(tgs.length===0)return void 0;"
        f"if(pref){{for(var p=0;p<tgs.length;p++)if(tgs[p]===pref)return pref}}"
        f"var best=tgs[0],bestHp=999;"
        f"for(var j=0;j<tgs.length;j++){{var tg=tgs[j];"
        f"var mv=tg.e2?{lit}.mv(tg):1;var sc=(tg.s2?tg.s2():1)+(mv<=0?10:0);"
        f"if(sc<bestHp){{bestHp=sc;best=tg}}}}"
        f"return best}},t}}({base})"
    )


def inject_smart_ai(
    script_bytes: bytes,
    weights: Sequence[float] | None = None,
    *,
    extra_models: dict[int, Sequence[float]] | None = None,
    include_focus_bot: bool = False,
    imit_model: dict | None = None,
    profile: dict | None = None,
    temperature: float = 0.0,
    ablation: str = "both",
    compress_level: int = 6,
    presets: Sequence[int] = (0, 1, 2),
) -> bytes:
    """Inject SmartAi presets (and optional extra_models / focus bot) into a compressed battleScript blob.
    `profile`: the abilities' effect profiles ({"<unit id>:<slot>": PROFILE_FIELDS values}; default the imit model's
    own, else none: the profile features are 0), the script's _PROF table. `presets`: which of the SmartAi presets
    (0: En's pool, 1: li / oi's, 2: Jn's) the script gets; ImitAi needs 0 (a script with fewer is smaller: a client's
    script slot)."""
    js = decompress_script(script_bytes)
    sym = _locate_symbols(js)
    w = DEFAULT_WEIGHTS if weights is None else weights
    classes_js: list[str] = []
    cases_js: list[str] = []
    var_n, add_m = sym["var_n"], sym["add_method"]

    if profile is None and imit_model is not None:
        profile = imit_model.get("profile")
    prof = {k: [round(float(x), 5) for x in v] for k, v in (profile or {}).items()}
    if any(len(v) != len(PROFILE_FIELDS) for v in prof.values()):
        raise ValueError(f"profile entries need {len(PROFILE_FIELDS)} values (PROFILE_FIELDS)")
    classes_js.append(",_PROF=" + json.dumps(prof, separators=(",", ":")))
    if imit_model is not None and 0 not in presets:
        raise ValueError("ImitAi extends SmartAi preset 0: presets must include it")
    # the generic SmartAi presets matching En (0), li/oi (1), Jn (2) skill-pool rules
    for idx, (ai_id, pmode) in enumerate(((SMART_AI_ID, 0), (SMART_AI_PVE_ID, 1), (SMART_AI_EXP_ID, 2))):
        if idx not in presets:
            continue
        cls = f"_SmartAiP{idx}"
        classes_js.append(_smart_ai_js(sym, cls, w, pool_mode=pmode, temperature=temperature, ablation=ablation))
        cases_js.append(f"case {ai_id}:{var_n}.{add_m}(new {cls});break;")

    if imit_model is not None:  # after the SmartAi presets: it extends _SmartAiP0
        classes_js.append(_imit_ai_js(sym, "_ImitAi", imit_model))
        cases_js.append(f"case {IMIT_AI_ID}:{var_n}.{add_m}(new _ImitAi);break;")
        classes_js.append(_imit_ai_pve_js(sym))
        cases_js.append(f"case {IMIT_AI_PVE_ID}:{var_n}.{add_m}(new _ImitAiPve);break;")

    if include_focus_bot:
        classes_js.append(_focus_bot_js(sym, "_FocusBot"))
        cases_js.append(f"case {FOCUS_BOT_ID}:{var_n}.{add_m}(new _FocusBot);break;")

    if extra_models:
        for idx, (ai_id, ew) in enumerate(extra_models.items()):
            cls = f"_SmartAiX{idx}"
            classes_js.append(_smart_ai_js(sym, cls, ew, pool_mode=0, temperature=temperature, ablation=ablation))
            cases_js.append(f"case {int(ai_id)}:{var_n}.{add_m}(new {cls});break;")

    cls_pos = int(sym["insert_class_at"])
    case_pos = int(sym["insert_case_at"])
    out = js[:cls_pos] + "".join(classes_js) + js[cls_pos:case_pos] + "".join(cases_js) + js[case_pos:]
    return compress_script(out, level=compress_level)


# --- the host AI: stock En with its decisions put to __host (the training tools' lookahead, the battle server's planner)

HOST_AI_ID = 9001000000000200


def host_ai_js(sym: dict, pick_model: dict | None = None) -> str:
    """Stock En with each decision put to the host. Options are built the way SmartAi builds them (smart_ai._pk);
    for a spell the last option is casting none. -1 from the host: stock En's own choice; -2 (a unit's ability, with
    `pick_model`): the model's pick (imit_pick_js), as ImitAi would decide."""
    ext, en = sym["extends_fn"], sym["default_ai_cls"]
    smart = "_SmartAiP0"  # SmartAi's En preset: its option list and features
    return (
        f",_HostAi=function(n){{"
        f"var PICK={imit_pick_js(pick_model) if pick_model else 'null'};"
        f"function t(){{var e=null!==n&&n.apply(this,arguments)||this;e._bu=void 0;e._ba=void 0;e._bt=void 0;return e}}"
        f"var S={smart}.prototype;"
        f"return {ext}(t,n),"
        # the options and their features as SmartAi's presets list them (smart_ai: OPTION_FEATURES), stock En otherwise
        f"t.prototype._opts=S._opts,t.prototype._feats=S._feats,t.prototype._fv=S._fv,t.prototype._st=S._st,"
        f"t.prototype._cnt=S._cnt,t.prototype._tc=S._tc,t.prototype._xf=S._xf,t.prototype._pfx=S._pfx,"
        # every unit's state, for the profile mode: [id in the battle, team, alive, health, shield / max health,
        # buffs, debuffs, crowd-controlled]
        f"t.prototype._snap=function(){{var me=this,out=[];this.vt.y4(function(u){{if(!u||!u.Bn||!u.lt)return;"
        f"var q=u.Zr?u.Zr():null;out.push([u.Bn(),u.lt(),u.Kr&&u.Kr()?1:0,u.s2?u.s2():0,"
        f"q?(u.a0?u.a0():0)/Math.max(1,q.z||1):0,me._cnt(u,{sym['q_cls']}.{sym['buff_prop']}),"
        f"me._cnt(u,{sym['q_cls']}.{sym['debuff_prop']}),q&&(q.tf||q.nf||q.rf)?1:0])}});return out}},"
        # every unit's state with its effects, for feature research:
        # [id in the battle, team, alive, health, shield / max health, [[effect kind, polarity, value, turns], ...]].
        # Each kind of effect is a class of its own: the kind is a hash of its prototype's method names (the same in
        # every battle of a script); value and turns are the effect's e0() and Lu() (stacks or duration, by kind)
        f"t.prototype._state=function(){{var out=[],H=this._kinds||(this._kinds=new Map());this.vt.y4(function(u){{"
        f"if(!u||!u.Bn||!u.lt)return;"
        f"var q=u.Zr?u.Zr():null,es=u.r2?u.r2(function(e){{return!!e}}):[],ef=[];"
        f"for(var i=0;i<es.length;i++){{var e=es[i],pr=Object.getPrototypeOf(e),h=H.get(pr);"
        f"if(h===void 0){{var sg=Object.getOwnPropertyNames(pr).sort().join(),x=5381;"
        f"for(var j=0;j<sg.length;j++)x=((x*33)^sg.charCodeAt(j))>>>0;h=x;H.set(pr,h)}}"
        f"ef.push([h,e.Qu?e.Qu():-1,e.e0?e.e0():0,e.Lu?e.Lu():0])}}"
        f"out.push([u.Bn(),u.lt(),u.Kr&&u.Kr()?1:0,u.s2?u.s2():0,q?(u.a0?u.a0():0)/Math.max(1,q.z||1):0,ef])}});"
        f"return out}},"
        f"t.prototype._ask=function(c,abs,sp){{"
        f"this._bu=void 0;var o=this._opts(c,abs,sp),n=o.length+(sp?1:0);if(n===0)return null;"
        f"var me=this,k=__host(sp?1:0,n,c.lt(),function(){{return me._feats(c,o,sp)}},function(){{return me._snap()}},function(){{return me._state()}});"
        f"if(k===-2&&PICK&&!sp)k=PICK(this._feats(c,o,sp));if(k<0)return null;"
        f"if(sp&&k===o.length)return{{a:void 0}};"
        f"this._bu=c;this._ba=o[k][0];this._bt=o[k][1];return{{a:o[k][0]}}}},"
        f"t.prototype.Kv=function(pl){{"
        f"var abs=[];if(pl&&pl.p8)for(var i=0,r=pl.p8;i<r.length;i++)if(r[i]&&r[i].zt&&r[i].zt.A8)abs.push(r[i].zt.A8);"
        f"var q=this._ask(pl,abs,!0);return q===null?n.prototype.Kv.call(this,pl):q.a}},"
        f"t.prototype.Yv=function(u){{"
        f"var abs=[];if(u&&u.zt&&u.zt.y3)for(var k in u.zt.y3){{var a=u.Nt(+k);if(a&&0==a.fg)abs.push(a)}}"
        f"var q=this._ask(u,abs,!1);return q===null?n.prototype.Yv.call(this,u):q.a}},"
        f"t.prototype.wv=function(c,a,tgs,pref){{"
        f"if(this._bu===c&&this._ba===a&&this._bt){{var l=tgs||this.lv(c,a);"
        f"for(var q=0;q<l.length;q++)if(l[q]===this._bt)return this._bt}}"
        f"return n.prototype.wv.apply(this,arguments)}},t}}({en})"
    )


def inject_host_ai(js: str, pick_model: dict | None = None) -> str:
    """The script text (SmartAi already injected: inject_smart_ai) with the host AI as AI id HOST_AI_ID."""
    sym = _locate_symbols(js)
    case = f"case {HOST_AI_ID}:{sym['var_n']}.{sym['add_method']}(new _HostAi);break;"
    cls_pos, case_pos = int(sym["insert_class_at"]), int(sym["insert_case_at"])
    return js[:cls_pos] + host_ai_js(sym, pick_model) + js[cls_pos:case_pos] + case + js[case_pos:]
