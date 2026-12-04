"""Odhad živin jídla podle názvu.

1) Když je v nastavení API klíč Anthropic, zeptá se modelu Claude (přesnější, umí libovolné jídlo
   i „2 rohlíky se šunkou a 300 ml kakaa“).
2) Jinak (nebo při chybě) použije vestavěnou tabulku běžných českých jídel – zdarma, bez internetu.

Hodnoty jsou vždy jen odhad – uživatel je před uložením může upravit.
"""
import difflib
import json
import logging
import re
import unicodedata
import urllib.request

log = logging.getLogger("glukoradce.foods")

DEFAULT_MODEL = "claude-haiku-4-5"

# název: (sacharidy g, tuky g, bílkoviny g, popis porce)
FOODS = {
    "pizza": (95, 35, 35, "celá pizza (32 cm)"),
    "pizza salámová": (95, 40, 38, "celá pizza (32 cm)"),
    "pizza margherita": (90, 30, 30, "celá pizza (32 cm)"),
    "pizza šunková": (92, 32, 40, "celá pizza (32 cm)"),
    "pizza hawai": (98, 30, 38, "celá pizza (32 cm)"),
    "pizza quattro formaggi": (88, 45, 42, "celá pizza (32 cm)"),
    "kousek pizzy": (12, 4, 4, "1 dílek z 8"),
    "svíčková s knedlíkem": (75, 30, 30, "talíř, 5 knedlíků"),
    "guláš s knedlíkem": (70, 30, 35, "talíř, 5 knedlíků"),
    "vepřo knedlo zelo": (75, 35, 35, "talíř, 5 knedlíků"),
    "houskový knedlík": (14, 0.5, 2, "1 plátek"),
    "bramborový knedlík": (16, 0.5, 2, "1 plátek"),
    "smažený sýr s hranolkami": (75, 45, 30, "talíř"),
    "smažený sýr s bramborem": (55, 40, 30, "talíř"),
    "smažený řízek s bramborem": (50, 30, 35, "talíř"),
    "smažený řízek s bramborovým salátem": (65, 45, 35, "talíř"),
    "kuřecí řízek s hranolkami": (60, 35, 40, "talíř"),
    "hranolky": (45, 15, 4, "porce 150 g"),
    "rajská s knedlíkem": (80, 15, 25, "talíř"),
    "koprová s knedlíkem": (75, 20, 25, "talíř"),
    "špagety boloňské": (80, 20, 30, "talíř"),
    "špagety carbonara": (75, 40, 30, "talíř"),
    "lasagne": (60, 35, 35, "porce 400 g"),
    "těstoviny se sýrovou omáčkou": (75, 35, 25, "talíř"),
    "rizoto": (70, 20, 25, "talíř"),
    "smažená rýže": (70, 20, 20, "talíř"),
    "kuřecí kung pao": (60, 25, 35, "talíř s rýží"),
    "kuře na kari s rýží": (65, 20, 35, "talíř"),
    "sushi": (70, 8, 25, "set 8 ks"),
    "kebab v pitě": (60, 30, 35, "1 kebab"),
    "kebab box": (55, 30, 40, "1 box s hranolkami"),
    "hamburger": (45, 25, 25, "1 burger"),
    "cheeseburger": (35, 15, 18, "1 ks (fast food)"),
    "big mac": (45, 25, 25, "1 ks"),
    "hamburger s hranolkami": (85, 40, 30, "menu"),
    "hot dog": (30, 15, 10, "1 ks"),
    "párek v rohlíku": (30, 15, 10, "1 ks"),
    "langoš": (55, 25, 12, "1 ks se sýrem a kečupem"),
    "bramborák": (20, 10, 4, "1 ks"),
    "palačinky": (45, 12, 10, "2 ks s džemem"),
    "lívance": (50, 15, 12, "4 ks"),
    "ovocné knedlíky": (80, 20, 15, "5 ks s tvarohem a máslem"),
    "buchtičky s krémem": (85, 15, 15, "porce"),
    "rohlík": (28, 1.5, 4.5, "1 ks (43 g)"),
    "houska": (28, 1.5, 4.5, "1 ks"),
    "chléb": (25, 1, 4, "1 krajíc (50 g)"),
    "chléb s máslem a šunkou": (25, 10, 10, "1 krajíc"),
    "rohlík s máslem a sýrem": (28, 12, 10, "1 ks"),
    "toast se šunkou a sýrem": (30, 12, 14, "2 plátky"),
    "croissant": (30, 15, 6, "1 ks"),
    "kobliha": (35, 15, 5, "1 ks"),
    "koláč": (35, 10, 5, "1 ks"),
    "bábovka": (30, 12, 4, "1 plátek"),
    "štrůdl": (35, 10, 3, "1 kousek"),
    "dort": (45, 20, 6, "1 řez"),
    "zmrzlina": (25, 10, 4, "2 kopečky"),
    "čokoláda": (25, 15, 3, "1/2 tabulky (50 g)"),
    "tatranka": (20, 10, 3, "1 ks"),
    "müsli tyčinka": (18, 5, 3, "1 ks"),
    "sušenky": (25, 10, 3, "5 ks"),
    "jablko": (15, 0, 0.5, "1 ks"),
    "banán": (25, 0.3, 1.3, "1 ks"),
    "pomeranč": (15, 0, 1, "1 ks"),
    "hroznové víno": (18, 0, 0.5, "hrst (100 g)"),
    "jogurt ovocný": (20, 4, 6, "1 kelímek (150 g)"),
    "jogurt bílý": (7, 5, 6, "1 kelímek (150 g)"),
    "müsli s mlékem": (55, 10, 15, "miska"),
    "ovesná kaše": (45, 8, 12, "miska"),
    "cornflakes s mlékem": (45, 5, 10, "miska"),
    "vejce se slaninou": (2, 25, 20, "2 vejce"),
    "míchaná vejce": (2, 15, 18, "3 vejce"),
    "omeleta": (5, 20, 20, "3 vejce se sýrem"),
    "mléko": (12, 9, 8, "sklenice 250 ml"),
    "kakao": (30, 8, 9, "hrnek 300 ml"),
    "cola": (35, 0, 0, "330 ml"),
    "džus": (25, 0, 1, "250 ml"),
    "pivo": (15, 0, 2, "0,5 l"),
    "nealko pivo": (25, 0, 2, "0,5 l"),
    "čočka s párkem": (55, 20, 30, "talíř"),
    "fazolová polévka": (30, 8, 12, "talíř"),
    "bramboračka": (25, 8, 5, "talíř"),
    "gulášová polévka": (20, 10, 15, "talíř"),
    "kulajda": (20, 15, 8, "talíř"),
    "vývar s nudlemi": (15, 3, 6, "talíř"),
    "bramborová kaše": (35, 8, 4, "porce 250 g"),
    "brambory vařené": (35, 0, 4, "porce 200 g"),
    "rýže vařená": (45, 0.5, 4, "porce 150 g"),
    "těstoviny vařené": (45, 1, 7, "porce 150 g"),
    "kuřecí prsa grilovaná": (0, 5, 45, "porce 200 g"),
    "losos": (0, 20, 40, "porce 200 g"),
    "steak": (0, 25, 50, "porce 250 g"),
    "salát caesar": (20, 30, 30, "velká miska"),
    "zeleninový salát": (10, 10, 3, "miska s dresinkem"),
    "řecký salát": (12, 25, 12, "miska"),
    "wrap kuřecí": (45, 20, 30, "1 ks"),
    "bageta se šunkou": (55, 15, 22, "1 ks"),
    "sendvič": (40, 15, 18, "1 ks"),
    "chlebíček": (12, 8, 5, "1 ks"),
    "tortilla chips": (35, 15, 4, "porce 60 g"),
    "brambůrky": (30, 20, 3, "porce 60 g"),
    "popcorn": (30, 12, 4, "malá porce"),
    # suroviny / části jídla (pro skládání „X a Y“)
    "mozzarella": (2, 22, 23, "1 koule (125 g)"),
    "sýr eidam": (0.5, 5, 5, "1 plátek (20 g)"),
    "sýr": (0.5, 5, 5, "1 plátek (20 g)"),
    "tavený sýr": (1, 5, 2, "1 trojúhelníček (17 g)"),
    "cottage": (3, 4, 12, "1/2 kelímku (100 g)"),
    "tvaroh": (4, 1, 12, "1/2 kelímku (125 g)"),
    "šunka": (0.3, 0.6, 4, "1 plátek (20 g)"),
    "salám": (0.3, 6, 3, "1 plátek (20 g)"),
    "slanina": (0, 8, 3, "1 plátek (20 g)"),
    "párek": (1, 15, 7, "1 ks (60 g)"),
    "máslo": (0, 8, 0, "10 g (na 1 krajíc)"),
    "vejce": (0.5, 5, 6, "1 ks"),
    "vejce natvrdo": (0.5, 5, 6, "1 ks"),
    "med": (17, 0, 0, "1 lžíce (20 g)"),
    "džem": (12, 0, 0, "1 lžíce (20 g)"),
    "nutella": (17, 9, 2, "1 lžíce (30 g)"),
    "arašídové máslo": (4, 15, 8, "1 lžíce (30 g)"),
    "avokádo": (2, 15, 2, "1/2 ks"),
    "ořechy": (3, 18, 5, "hrst (30 g)"),
    "rajče": (4, 0, 1, "1 ks"),
    "okurka": (3, 0, 1, "1/2 ks"),
    "paprika": (6, 0, 1, "1 ks"),
    "mrkev": (6, 0, 1, "1 ks"),
    "kukuřice": (20, 1, 3, "1/2 plechovky (100 g)"),
    "tuňák": (0, 1, 25, "1 plechovka (100 g)"),
    "kuřecí maso": (0, 3, 22, "100 g"),
    "hovězí maso": (0, 10, 22, "100 g"),
    "vepřové maso": (0, 15, 20, "100 g"),
    "rybí prsty": (5, 3, 3, "1 ks"),
    "ovesné vločky": (25, 3, 5, "40 g"),
    "rýže": (45, 0.5, 4, "porce 150 g vařené"),
    "brambory": (35, 0, 4, "porce 200 g"),
    "těstoviny": (45, 1, 7, "porce 150 g vařené"),
    "knedlík": (14, 0.5, 2, "1 plátek"),
    "hruška": (20, 0, 0.5, "1 ks"),
    "mandarinka": (8, 0, 0.5, "1 ks"),
    "jahody": (8, 0, 1, "hrst (100 g)"),
    "borůvky": (10, 0, 1, "hrst (100 g)"),
    "kiwi": (10, 0, 1, "1 ks"),
    "meloun": (10, 0, 1, "plátek (150 g)"),
    "smoothie": (30, 1, 3, "sklenice 300 ml"),
    "cappuccino": (8, 4, 4, "1 šálek"),
    "latte": (12, 6, 6, "1 velký šálek"),
    "káva s mlékem": (3, 1.5, 1.5, "1 šálek"),
    "čaj s cukrem": (10, 0, 0, "1 hrnek, 2 lžičky cukru"),
    "cukr": (5, 0, 0, "1 lžička"),
    "kečup": (5, 0, 0, "1 lžíce"),
    "majonéza": (0, 12, 0, "1 lžíce"),
    "tatarka": (1, 10, 0, "1 lžíce"),
    "hořčice": (1, 0, 0, "1 lžička"),
    "olej": (0, 10, 0, "1 lžíce"),
    "smetana": (2, 10, 1, "50 ml (33 %)"),
    "tortilla": (30, 4, 5, "1 placka"),
    "pita": (33, 1, 6, "1 ks"),
    "bageta": (55, 2, 10, "1 ks (100 g)"),
    "vánočka": (35, 6, 5, "1 krajíc"),
    "buchta": (35, 8, 5, "1 ks"),
}


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


_NORM_INDEX = {_norm(k): k for k in FOODS}


_NUM_WORDS = {"jeden": 1, "jedna": 1, "jedno": 1, "dva": 2, "dve": 2, "tri": 3, "ctyri": 4, "pet": 5, "sest": 6,
              "pul": 0.5, "pulka": 0.5, "polovina": 0.5, "ctvrt": 0.25}
_UNIT_WORDS = {"platek", "platky", "platku", "krajic", "krajice", "krajicu", "kus", "kusy", "kusu", "ks", "kousek",
               "kousky", "kousku", "porce", "porci", "lzice", "lzicka", "lzicky", "hrst", "sklenice", "hrnek",
               "kelimek", "balicek", "koule", "rohliky"}
_STOP = {"s", "se", "a", "na", "k", "ke", "v", "ve", "z", "ze", "o", "trochu", "velky", "velka", "velke", "maly", "mala",
         "male", "trosku", "mnou", "domaci", "cerstvy", "cerstva", "cerstve", "obycejny"}
_SPLIT_RE = re.compile(r"\s*(?:,|\+|;| a | s | se | plus )\s*")


def _match_one(q):
    """Najde položku tabulky pro jeden (už normalizovaný) výraz. Vrací původní klíč nebo None."""
    q = q.strip()
    if not q:
        return None
    if q in _NORM_INDEX:
        return _NORM_INDEX[q]
    keys = list(_NORM_INDEX)
    words = q.split()
    # slovo z dotazu je klíč (nebo klíč je obsažen v dotazu jako celé slovo/slova) – nejdelší shoda
    contained = [k for k in keys if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", q)]
    if contained:
        return _NORM_INDEX[max(contained, key=len)]
    # skloňování: shoda kmene slov (chleba ~ chleb, šunkou ~ šunka) u jednoslovných klíčů
    for k in keys:
        kw = k.split()
        if len(kw) == 1:
            n = max(3, min(4, len(kw[0]) - 1))
            if any(w[:n] == kw[0][:n] and abs(len(w) - len(kw[0])) <= 2 for w in words if len(w) >= 3):
                return _NORM_INDEX[k]
    # dotaz obsažený v klíči („kuřecí“ -> „kuřecí maso“) – jen když je dotaz aspoň 4 znaky; přednost má klíč začínající dotazem
    if len(q) >= 4:
        contained = [k for k in keys if q in k]
        if contained:
            return _NORM_INDEX[min(contained, key=lambda k: (0 if k.startswith(q) else 1, len(k)))]
    close = difflib.get_close_matches(q, keys, n=1, cutoff=0.75)
    return _NORM_INDEX[close[0]] if close else None


def _parse_part(part):
    """'2 platky chleba' -> (mnozstvi, gramy|None, 'chleba')."""
    qty, grams = None, None
    words = part.split()
    rest = []
    i = 0
    while i < len(words):
        w = words[i]
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)(g|ml|gramu|gram|kg)?", w)
        if m:
            v = float(m.group(1).replace(",", "."))
            unit = m.group(2) or (words[i + 1] if i + 1 < len(words) and words[i + 1] in ("g", "ml", "gramu", "gram", "kg") else None)
            if unit:
                grams = v * (1000 if unit == "kg" else 1)
                if not m.group(2):
                    i += 1
            else:
                qty = v
        elif w in _NUM_WORDS and qty is None:
            qty = _NUM_WORDS[w]
        elif w in _UNIT_WORDS or w in _STOP:
            pass
        else:
            rest.append(w)
        i += 1
    return qty, grams, " ".join(rest)


def _label_grams(label):
    m = re.search(r"(\d+)\s*(?:g|ml)", label)
    return float(m.group(1)) if m else None


def estimate_local(name):
    """Složí odhad z vestavěné tabulky – umí i více částí s množstvím
    („mozzarella a 2 plátky chleba“, „300 ml kakaa a rohlík“). Vrací dict nebo None."""
    q = _norm(name)
    if not q:
        return None
    whole = _match_one(q)
    parts = [p for p in _SPLIT_RE.split(" " + q + " ") if p.strip()]
    q_qty, q_grams, _ = _parse_part(q)
    if whole and (_norm(whole) == q or (len(parts) <= 1 and q_qty is None and q_grams is None)):
        c, f, p, label = FOODS[whole]
        return {"carbs": c, "fat": f, "protein": p, "portion_label": label,
                "note": f"Odhad z vestavěné tabulky (podle „{whole}“).", "source": "table"}
    tot = [0.0, 0.0, 0.0]
    used, short, unknown = [], [], []
    for part in parts:
        qty, grams, core = _parse_part(part)
        key = _match_one(core) or _match_one(part)
        if not key:
            unknown.append(part.strip())
            continue
        c, f, p, label = FOODS[key]
        mult = 1.0
        if grams and _label_grams(label):
            mult = grams / _label_grams(label)
        elif qty:
            m = re.match(r"(\d+)\s*(?!g\b|ml\b|cm\b)[a-zá-ž]", label)   # porce už je „2 ks“ -> 2 kusy = 1 porce
            per_portion = float(m.group(1)) if m and float(m.group(1)) <= 10 else 1.0
            mult = qty / per_portion
        for i, v in enumerate((c, f, p)):
            tot[i] += v * mult
        used.append((f"{mult:g}× " if mult != 1 else "") + key + f" ({label})")
        short.append((f"{mult:g}× " if mult != 1 else "") + key)
    if not used:
        return None
    note = "Složeno z tabulky: " + ", ".join(used) + "."
    if unknown:
        note += " Neznám: " + ", ".join(unknown) + " – doplňte ručně."
    return {"carbs": round(tot[0], 1), "fat": round(tot[1], 1), "protein": round(tot[2], 1),
            "portion_label": "porce (" + " + ".join(short) + ")",
            "note": note, "source": "table"}


def estimate_claude(name, api_key, model=None, timeout=30):
    """Zeptá se modelu Claude přes Anthropic API. Vrací dict nebo vyhodí výjimku."""
    model = model or DEFAULT_MODEL
    prompt = (
        "Jsi nutriční asistent pro diabetika 1. typu v Česku. Pro popsané jídlo odhadni obsah živin "
        "v gramech pro JEDNU typickou porci (nebo pro množství uvedené v popisu). Odpověz POUZE JSON "
        "objektem bez dalšího textu, s klíči: carbs (sacharidy g, číslo), fat (tuky g, číslo), "
        "protein (bílkoviny g, číslo), portion_label (krátký český popis porce, např. 'celá pizza 32 cm' "
        "nebo 'talíř 400 g'), note (jedna česká věta: z čeho odhad vychází, případně nejistota).\n\n"
        f"Jídlo: {name.strip()}"
    )
    body = json.dumps({"model": model, "max_tokens": 4000,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body, method="POST",
        headers={"content-type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as ex:
        detail = ex.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Anthropic API {ex.code}: {detail}") from ex
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("Model nevrátil JSON: " + text[:200])
    j = json.loads(m.group(0))
    out = {}
    for k in ("carbs", "fat", "protein"):
        try:
            out[k] = round(float(j.get(k, 0) or 0), 1)
        except (TypeError, ValueError):
            out[k] = 0.0
    out["portion_label"] = str(j.get("portion_label") or "porce")[:60]
    out["note"] = str(j.get("note") or "")[:300]
    out["source"] = "claude"
    return out


def estimate_photo(image_b64, media_type="image/jpeg", hint="", api_key=None, model=None, timeout=60):
    """Rozpozná jídlo z fotky přes Claude (vision) a odhadne živiny. Vrací dict (případně s 'error')."""
    if not api_key:
        return {"error": "Rozpoznání z fotky dělá Claude – v Nastavení → „Odhad živin jídla“ vložte API klíč Anthropic."}
    if not image_b64:
        return {"error": "Fotka se nenahrála, zkuste to znovu."}
    model = model or DEFAULT_MODEL
    hint = (hint or "").strip()
    prompt = (
        "Jsi nutriční asistent pro diabetika 1. typu v Česku. Na fotce je jídlo, které se chystá sníst. "
        "Poznej, co to je, odhadni velikost porce podle talíře, příboru, obalu nebo ruky a spočítej živiny "
        "pro CELÉ jídlo na fotce. Když je na fotce etiketa s nutričními hodnotami, vycházej z ní. "
        + (f"Uživatel k fotce dodal: „{hint}“ – ber to jako přednostní informaci. " if hint else "")
        + "Odpověz POUZE JSON objektem bez dalšího textu, s klíči: name (krátký český název jídla), "
        "carbs (sacharidy g, číslo), fat (tuky g, číslo), protein (bílkoviny g, číslo), "
        "portion_label (krátký popis porce, např. 'talíř cca 400 g'), confidence ('vysoká', 'střední' nebo 'nízká'), "
        "note (1–2 české věty: co na fotce vidíš, z čeho odhad vychází a co je nejisté), "
        "items (seznam jednotlivých položek na talíři, každá {\"name\": český název, \"grams\": odhad hmotnosti v g, "
        "\"carbs\", \"fat\", \"protein\": gramy živin v TÉTO hmotnosti}; součet položek = celkové hodnoty). "
        "Hmotnost odhaduj realisticky a uveď v note, podle čeho (velikost talíře, příbor…). "
        "Když na fotce žádné jídlo není, vrať {\"error\": \"popis\"}."
    )
    content = [{"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
               {"type": "text", "text": prompt}]
    body = json.dumps({"model": model, "max_tokens": 6000, "messages": [{"role": "user", "content": content}]}).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body, method="POST",
        headers={"content-type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return {"error": "Claude nevrátil čitelný odhad: " + text[:200]}
        j = json.loads(m.group(0))
    except urllib.error.HTTPError as ex:
        detail = ex.read().decode(errors="replace")[:300]
        log.warning("Odhad z fotky selhal: %s %s", ex.code, detail)
        return {"error": f"Anthropic API {ex.code}: {detail}"}
    except Exception as ex:  # noqa: BLE001
        log.warning("Odhad z fotky selhal: %s", ex)
        return {"error": f"Odhad z fotky selhal: {ex}"}
    if j.get("error"):
        return {"error": "Claude na fotce nenašel jídlo: " + str(j["error"])[:200]}
    out = {}
    for k in ("carbs", "fat", "protein"):
        try:
            out[k] = round(float(j.get(k, 0) or 0), 1)
        except (TypeError, ValueError):
            out[k] = 0.0
    out["name"] = str(j.get("name") or "")[:80]
    out["portion_label"] = str(j.get("portion_label") or "porce")[:60]
    conf = str(j.get("confidence") or "")[:20]
    out["note"] = (str(j.get("note") or "")[:400] + (f" (jistota: {conf})" if conf else "")).strip()
    items = []
    for it in (j.get("items") or [])[:12]:
        try:
            g = float(it.get("grams") or 0)
            row = {"name": str(it.get("name") or "")[:60], "grams": round(g)}
            for k in ("carbs", "fat", "protein"):
                row[k] = round(float(it.get(k) or 0), 1)
            if g > 0:
                items.append(row)
        except (TypeError, ValueError, AttributeError):
            continue
    if items:
        out["items"] = items
        for k in ("carbs", "fat", "protein"):
            out[k] = round(sum(i[k] for i in items), 1)
    out["source"] = "claude-photo"
    return out


# hodnoty na 100 g (sacharidy, tuky, bílkoviny) – pro zadávání jídla po složkách s gramáží
FOODS100 = {
    "rýže vařená": (28, 0.3, 2.7), "těstoviny vařené": (31, 1, 6), "brambory vařené": (17, 0.1, 2),
    "bramborová kaše": (15, 4, 2), "hranolky": (35, 14, 3.5), "bramborový salát": (13, 8, 2),
    "opékané brambory": (22, 5, 2.5), "houskový knedlík": (46, 1.5, 7), "bramborový knedlík": (33, 0.5, 4),
    "chléb": (48, 1.5, 8), "rohlík": (56, 4, 9), "toustový chléb": (48, 4, 8), "bageta": (55, 2, 10),
    "tortilla": (50, 7, 8), "kuskus vařený": (23, 0.2, 4), "bulgur vařený": (19, 0.2, 3),
    "quinoa vařená": (21, 2, 4.4), "ovesné vločky": (60, 7, 13), "čočka vařená": (20, 0.4, 9),
    "fazole vařené": (22, 0.5, 8), "cizrna vařená": (27, 2.6, 9), "kukuřice": (19, 1.2, 3.2),
    "kuřecí prsa": (0, 3.6, 31), "kuřecí stehno": (0, 10, 26), "kuřecí řízek": (9, 13, 22),
    "vepřový řízek": (9, 14, 24), "smažený řízek": (9, 14, 23), "vepřová pečeně": (0, 14, 27),
    "hovězí maso": (0, 10, 30), "steak": (0, 12, 27), "mleté maso": (0, 15, 26),
    "kuřecí roláda": (3, 10, 22), "sekaná": (7, 16, 16), "párek": (1, 25, 12), "šunka": (1, 3, 18),
    "slanina": (0, 40, 14), "losos": (0, 13, 22), "rybí filé": (0, 1, 18), "smažené rybí filé": (12, 11, 15),
    "tuňák": (0, 1, 26), "vejce": (0.7, 10, 13), "eidam": (0, 26, 27), "sýr": (0, 26, 26),
    "smažený sýr": (12, 24, 20), "mozzarella": (1.5, 18, 18), "halloumi": (2, 25, 22), "parmazán": (0, 29, 36),
    "tvaroh": (3.5, 4.5, 12), "cottage": (3, 4, 12), "jogurt bílý": (4.7, 3.5, 4), "řecký jogurt": (4, 10, 7),
    "jogurt ovocný": (13, 3, 3.5), "mléko": (4.8, 1.5, 3.4), "smetana": (3, 30, 2.5), "máslo": (0.6, 82, 0.7),
    "svíčková omáčka": (9, 9, 2), "rajská omáčka": (12, 4, 2), "koprová omáčka": (8, 8, 3),
    "smetanová omáčka": (6, 12, 2), "guláš": (4, 8, 12), "kečup": (24, 0, 1.5), "majonéza": (2, 75, 1),
    "tatarka": (6, 45, 1), "zelenina": (5, 0.2, 1.5), "zeleninový salát": (4, 3, 1.2), "rajče": (3.5, 0.2, 1),
    "okurka": (3, 0.1, 0.7), "paprika": (5, 0.3, 1), "mrkev": (8, 0.2, 1), "brokolice": (4, 0.4, 3),
    "kysané zelí": (4, 0.2, 1.2), "dušené zelí": (9, 3, 1.5), "jablko": (12, 0.2, 0.3), "banán": (21, 0.3, 1.1),
    "pomeranč": (9, 0.2, 1), "hroznové víno": (16, 0.2, 0.6), "jahody": (6, 0.4, 0.7), "borůvky": (12, 0.3, 0.7),
    "pizza": (28, 10, 11), "palačinka": (24, 7, 6), "čokoláda": (55, 31, 6), "zmrzlina": (23, 10, 3.5),
    "dort": (45, 17, 5), "sušenky": (65, 22, 6), "müsli": (65, 8, 10), "cornflakes": (84, 1, 7),
    "med": (80, 0, 0), "džem": (60, 0, 0), "cukr": (100, 0, 0), "nutella": (57, 31, 6), "ořechy": (15, 55, 20),
    "popcorn": (60, 20, 9), "brambůrky": (50, 34, 6), "cola": (10.6, 0, 0), "džus": (10, 0, 0.5),
    "pivo": (3, 0, 0.4), "kakao": (10, 2.5, 3.3),
}
_N100 = {_norm(k): k for k in FOODS100}


def per100_local(name):
    q = _norm(name)
    if not q:
        return None
    hit = _N100.get(q)
    if not hit:
        cont = [k for k in _N100 if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", q)]
        if cont:
            hit = _N100[max(cont, key=len)]
    if not hit:
        qw = [w for w in q.split() if len(w) >= 3]
        cand = [k for k in _N100 if qw and all(w in k.split() for w in qw)]
        if cand:
            hit = _N100[min(cand, key=len)]
    if not hit:
        words = [w for w in q.split() if len(w) >= 4]
        for k in _N100:
            kw = k.split()
            if all(any(w[:4] == x[:4] for w in words) for x in kw if len(x) >= 4) and any(len(x) >= 4 for x in kw):
                hit = _N100[k]
                break
    if not hit:
        qs = [w[:4] for w in q.split() if len(w) >= 3]
        cand = [k for k in _N100 if qs and all(any(x[:4] == w for x in k.split()) for w in qs)]
        if cand:
            hit = _N100[min(cand, key=len)]
    if not hit:
        close = difflib.get_close_matches(q, list(_N100), n=1, cutoff=0.75)
        hit = _N100[close[0]] if close else None
    if not hit:
        return None
    c, f, p = FOODS100[hit]
    return {"name": hit, "carbs100": c, "fat100": f, "protein100": p, "source": "table"}


def per100(name, api_key=None, model=None, timeout=30):
    """Živiny na 100 g pro surovinu/přílohu. Tabulka, jinak Claude (když je klíč)."""
    loc = per100_local(name)
    if loc or not api_key:
        return loc or {"error": "Nemám v tabulce – zadejte hodnoty ručně nebo vložte API klíč Anthropic."}
    prompt = ("Uveď průměrné nutriční hodnoty na 100 g pro potravinu (v podobě, jak se běžně jí v Česku, tj. "
              f"uvařená/upravená): „{name.strip()}“. Odpověz POUZE JSON: "
              "{\"name\": český název, \"carbs100\": číslo, \"fat100\": číslo, \"protein100\": číslo}.")
    body = json.dumps({"model": model or DEFAULT_MODEL, "max_tokens": 2000,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST",
                                 headers={"content-type": "application/json", "x-api-key": api_key,
                                          "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        j = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        return {"name": str(j.get("name") or name)[:60], "carbs100": float(j.get("carbs100") or 0),
                "fat100": float(j.get("fat100") or 0), "protein100": float(j.get("protein100") or 0),
                "source": "claude"}
    except Exception as ex:  # noqa: BLE001
        return {"error": f"Odhad selhal: {ex}"}


def estimate(name, api_key=None, model=None):
    """Hlavní vstup: Claude když je klíč, jinak tabulka. Vždy vrací dict (může být s 'error')."""
    if not (name or "").strip():
        return {"error": "Zadejte název jídla."}
    err = None
    if api_key:
        try:
            return estimate_claude(name, api_key, model)
        except Exception as ex:  # noqa: BLE001
            err = f"{ex}"
            log.warning("Odhad přes Claude selhal: %s", ex)
    local = estimate_local(name)
    if local:
        if err:
            local["note"] += f" (Claude nedostupný: {err[:120]})"
        return local
    return {"error": ("Jídlo nemám v tabulce – zadejte hodnoty ručně, nebo v Nastavení vložte API klíč "
                      "Anthropic, aby odhad dělal Claude.") + (f" ({err[:120]})" if err else "")}
