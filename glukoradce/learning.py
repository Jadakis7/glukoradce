"""Učení napříč jídly.

Pořadí důležitosti při návrhu dávky (od nejsilnějšího):
  1. totéž jídlo (vlastní historie),
  2. podobná jídla / kombinace (stejné složky ve stejném poměru, nebo podobný název),
  3. jednotlivé složky (např. „bramborová kaše“ naučená z jiných jídel),
  4. výchozí parametry (ICR/ISF).
Denní doba se neučí potichu – z vyhodnocených jídel se jen počítá návrh úpravy ICR,
který uživatel potvrdí v Nastavení.
"""
import datetime as dt
import json
import re
import statistics
import time
import unicodedata

STOP = {"s", "se", "a", "na", "k", "ke", "z", "ze", "v", "ve", "o", "do", "po", "pod", "bez", "se", "domaci",
        "velky", "velka", "velke", "maly", "mala", "male", "porce", "talir", "kus", "ks", "cca", "g", "ml",
        "gram", "gramu", "gramy", "kousek", "trochu", "dva", "dve", "tri", "jeden", "jedna"}
BLOCKS = [("05:00", "10:00", "ráno"), ("10:00", "15:00", "poledne"), ("15:00", "21:00", "večer"), ("21:00", "05:00", "noc")]


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


_END = re.compile(r"(ami|ovou|ova|ove|ovy|eho|emu|ych|ymi|emi|ou|em|im|ym|a|y|u|e|i|o)$")


def stems(name):
    """Hrubé české kmeny slov (ryba/ryby/rybou -> ryb), bez čísel a výplňových slov."""
    out = set()
    for w in norm(name).split():
        if len(w) <= 2 or w in STOP or w.isdigit():
            continue
        st = _END.sub("", w) if len(w) >= 4 else w
        out.add(st[:5])
    return out


def comp_key(name):
    st = sorted(stems(name))
    return " ".join(st) if st else norm(name)


def ensure_schema(db):
    with db._lock:
        c = db._conn
        c.execute("CREATE TABLE IF NOT EXISTS component_params(key TEXT PRIMARY KEY, name TEXT, now_mult REAL DEFAULT 1.0,"
                  " late_mult REAL DEFAULT 1.0, n INTEGER DEFAULT 0, updated_ts INTEGER)")
        try:
            c.execute("ALTER TABLE meals ADD COLUMN components TEXT")
        except Exception:  # noqa: BLE001 – sloupec už existuje
            pass
        c.commit()


def meal_components(meal):
    raw = (meal or {}).get("components")
    if not raw:
        return []
    try:
        comps = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    out = []
    for x in comps or []:
        try:
            out.append({"name": str(x.get("name") or "")[:60], "grams": float(x.get("grams") or 0),
                        "carbs": float(x.get("carbs") or 0), "fat": float(x.get("fat") or 0),
                        "protein": float(x.get("protein") or 0)})
        except (TypeError, ValueError, AttributeError):
            continue
    return [x for x in out if x["name"]]


def set_components(db, meal_id, comps):
    clean = meal_components({"components": comps})
    db._x("UPDATE meals SET components=? WHERE id=?", (json.dumps(clean, ensure_ascii=False) if clean else None, meal_id))
    return clean


def _shares(comps, how):
    tot, sh = 0.0, {}
    for c in comps:
        v = c["grams"] if how == "grams" else c["carbs"] if how == "carbs" else c["fat"] * 9 + c["protein"] * 4
        k = comp_key(c["name"])
        sh[k] = sh.get(k, 0) + max(0.0, v)
        tot += max(0.0, v)
    return {k: v / tot for k, v in sh.items()} if tot > 0 else {}


def similarity(m1, m2):
    """0–1: jak moc jsou dvě jídla stejná kombinace."""
    c1, c2 = meal_components(m1), meal_components(m2)
    best = 0.0
    if c1 and c2:
        s1, s2 = _shares(c1, "grams"), _shares(c2, "grams")
        best = sum(min(v, s2.get(k, 0)) for k, v in s1.items())
    t1, t2 = stems(m1.get("name")), stems(m2.get("name"))
    if t1 and t2:
        best = max(best, 0.8 * len(t1 & t2) / len(t1 | t2))
    return best


def component_param(db, key):
    return db._q("SELECT * FROM component_params WHERE key=?", (key,), one=True)


def blended(db, meal):
    """Naučené násobitele pro jídlo složené z vlastní historie, podobných jídel a složek."""
    own = db.meal_params(meal["id"]) if meal.get("id") else {"n_events": 0, "now_mult": 1.0, "late_mult": 1.0}
    n_own = own.get("n_events") or 0
    src = []          # (váha, now, late, popis)
    if not n_own:
        src.append((1.0, 1.0, 1.0, None))  # výchozí parametry (jen když jídlo nemá vlastní historii)
    if n_own:
        src.append((2.0 * min(n_own, 5), own["now_mult"], own["late_mult"], f"toto jídlo {n_own}×"))
    sim_w_cap = 2.0 * min(n_own, 5) / 2 if n_own >= 3 else None   # při vlastní historii mají podobná jídla menší váhu
    sims = []
    for other in db.meals(include_archived=True):
        if other["id"] == meal.get("id"):
            continue
        p = db.meal_params(other["id"])
        if not p.get("n_events"):
            continue
        s = similarity(meal, other)
        if s >= 0.4:
            sims.append((s * min(p["n_events"], 5), p["now_mult"], p["late_mult"],
                         f"podobné: {other['name']} {p['n_events']}× (shoda {s * 100:.0f} %)"))
    if sims and sim_w_cap is not None:
        tot = sum(w for w, *_ in sims)
        if tot > sim_w_cap:
            sims = [(w * sim_w_cap / tot, a, b, d) for w, a, b, d in sims]
    src += sorted(sims, key=lambda x: -x[0])[:4]
    comps = meal_components(meal)
    if comps and n_own < 3:
        for how, idx in (("carbs", 1), ("fp", 2)):
            sh = _shares(comps, how)
            cov, val, nsum, names = 0.0, 0.0, 0, []
            for k, share in sh.items():
                cp = component_param(db, k)
                if cp and cp["n"] and share >= 0.1:
                    cov += share
                    val += share * (cp["now_mult"] if idx == 1 else cp["late_mult"])
                    nsum += cp["n"]
                    names.append(f"{cp['name']} ×{(cp['now_mult'] if idx == 1 else cp['late_mult']):.2f}")
            if cov > 0:
                mult = val + (1 - cov) * 1.0
                w = 0.5 * cov * min(nsum, 5)
                desc = ("složky: " if idx == 1 else "složky (tuky/bílkoviny): ") + ", ".join(names)
                src.append((w, mult if idx == 1 else None, mult if idx == 2 else None, desc))

    def _avg(i):
        num = den = 0.0
        for row in src:
            v = row[i]
            if v is None:
                continue
            num += row[0] * v
            den += row[0]
        return round(num / den, 3) if den else 1.0

    return {"now_mult": _avg(1), "late_mult": _avg(2), "own_n": n_own,
            "sources": [d for _, _, _, d in src if d]}


def update_components(db, meal, obs_now, obs_late, flags, settings):
    """Po vyhodnocení jídla posune násobitele jeho složek (podle podílu sacharidů / tuků+bílkovin)."""
    comps = meal_components(meal)
    if not comps:
        return []
    step = settings.get("learn_step", 0.1)
    lo, hi = settings.get("mult_min", 0.6), settings.get("mult_max", 1.5)
    notes = []
    for how, obs, fl, col in (("carbs", obs_now, flags.get("now"), "now_mult"),
                              ("fp", obs_late, flags.get("late"), "late_mult")):
        if obs is None:
            continue
        was_high, was_low = fl or (False, False)
        for k, share in _shares(comps, how).items():
            if share < 0.15:
                continue
            cp = component_param(db, k)
            name = next((c["name"] for c in comps if comp_key(c["name"]) == k), k)
            cur = cp[col] if cp else 1.0
            d = max(-step, min(step, obs - cur)) * share
            if was_high:
                d = max(d, 0.0)
            if was_low:
                d = min(d, 0.0)
            new = round(max(lo, min(hi, cur + d)), 3)
            if cp:
                db._x(f"UPDATE component_params SET {col}=?, n=n+?, updated_ts=? WHERE key=?",
                      (new, 1 if col == "now_mult" else 0, int(time.time()), k))
            else:
                db._x("INSERT INTO component_params(key,name,now_mult,late_mult,n,updated_ts) VALUES(?,?,?,?,?,?)",
                      (k, name, new if col == "now_mult" else 1.0, new if col == "late_mult" else 1.0,
                       1, int(time.time())))
            if abs(new - cur) >= 0.005:
                notes.append(f"složka {name}: {'1.' if col == 'now_mult' else '2.'} dávka ×{cur:.2f} → ×{new:.2f}")
    return notes


def _block_of(ts):
    hm = dt.datetime.fromtimestamp(ts).strftime("%H:%M")
    for a, b, label in BLOCKS:
        if (a <= hm < b) if a < b else (hm >= a or hm < b):
            return a, b, label
    return BLOCKS[0]


def tod_suggestions(db, settings, min_events=3):
    """Návrhy úpravy ICR podle denní doby z vyhodnocených jídel (uživatel je musí potvrdit)."""
    from .recommender import profile_at
    groups = {}
    for e in db.meal_events(limit=1000):
        o = e.get("outcome") or {}
        if not isinstance(o, dict) or o.get("obs_now") in (None, 0):
            continue
        icr_used = ((e.get("explanation") or {}).get("inputs") or {}).get("icr")
        if not icr_used:
            continue
        groups.setdefault(_block_of(e["ts"]), []).append(icr_used / o["obs_now"])
    out = []
    for a, b, label in BLOCKS:
        vals = groups.get((a, b, label), [])
        h, m = map(int, a.split(":"))
        probe = dt.datetime.now().replace(hour=h, minute=m, second=0) + dt.timedelta(minutes=30)
        cur_icr = profile_at(settings, probe.timestamp())[0]
        row = {"start": a, "end": b, "label": label, "n": len(vals), "current_icr": cur_icr, "suggested_icr": None}
        if len(vals) >= min_events:
            med = statistics.median(vals)
            sug = round(max(cur_icr * 0.8, min(cur_icr * 1.2, med)) * 2) / 2
            if abs(sug - cur_icr) / cur_icr >= 0.08:
                row["suggested_icr"] = sug
        out.append(row)
    return out


def apply_tod(db, settings, start, icr):
    """Nastaví ICR pro jeden blok dne; ostatní bloky zachová (ICR/ISF/cíl, jak platily)."""
    from .recommender import profile_at
    segs = []
    for a, _b, _l in BLOCKS:
        h, m = map(int, a.split(":"))
        probe = dt.datetime.now().replace(hour=h, minute=m, second=0) + dt.timedelta(minutes=30)
        i, s, t = profile_at(settings, probe.timestamp())
        segs.append({"start": a, "icr": float(icr) if a == start else i, "isf": s, "target": t})
    return db.set_settings({"segments": segs})
