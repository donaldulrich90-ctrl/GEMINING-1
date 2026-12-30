"""Heures des engins par mois — reprise d'historique et contrat à l'heure (GEMining).

Pour les mois d'avant la plateforme, on ne connaît qu'un TOTAL d'heures par engin
et par mois. Ces totaux sont rangés à part (table `heures_engins`) :
  - aucun poste n'est inventé ;
  - les H-mètres, revenus et disponibilités actuels ne changent pas.

Un mois ne compte jamais deux fois pour un engin : les saisies de poste priment,
sauf si le total du fichier a été choisi (priorite = 1).

Contrat à l'heure : un taux par engin et par année ; chiffre d'affaires = heures ×
taux. Sans taux saisi, aucun montant n'est affiché.
"""
import io
import json
import re
import unicodedata
from datetime import date

from .db import get_connection

MOIS = ["JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOUT",
        "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DECEMBRE"]
MOIS_LONGS = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
DEVISES = {"USD": "$", "XOF": "FCFA", "EUR": "€"}
MAX_OCTETS = 5 * 1024 * 1024
_YM = re.compile(r"^20\d{2}-(0[1-9]|1[0-2])$")


def _up(v):
    s = unicodedata.normalize("NFD", "" if v is None else str(v))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").strip().upper()


def norm(v):
    """ADT 101, ADT-101 et adt101 désignent le même engin."""
    return re.sub(r"(^|\D)0+(?=\d)", r"\1", re.sub(r"[^A-Z0-9]", "", _up(v)))


def _nombre(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v and abs(v) != float("inf") else None
    s = re.sub(r"[\s\u00a0\u202f]", "", "" if v is None else str(v)).replace(",", ".")
    return float(s) if re.match(r"^-?\d+(\.\d+)?$", s) else None


def _vide(v):
    return v is None or str(v).strip() in ("", "-", "—")


# ---------------------------------------------------------------------------
# Lecture (fichier Excel ou tableau collé)
# ---------------------------------------------------------------------------
def lire_xlsx(contenu):
    if len(contenu) > MAX_OCTETS:
        raise ValueError("Fichier trop lourd (5 Mo maximum).")
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(contenu), data_only=True, read_only=True)
        return [[list(r) for r in ws.iter_rows(max_row=2000, max_col=200, values_only=True)] for ws in wb.worksheets]
    except Exception:
        raise ValueError("Fichier illisible : choisissez un fichier Excel .xlsx.")


def lire_texte(texte):
    """Cellules copiées dans Excel : colonnes séparées par des tabulations."""
    return [[[c.strip() for c in ligne.split("\t")] for ligne in str(texte)[:500000].splitlines()]]


def analyser(feuilles, annee_defaut=None):
    """Repère les tableaux « MOIS × engins ». Les tableaux de métrage sont ignorés."""
    blocs, ignores = [], 0
    for rows in feuilles:
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                if _up(cell) != "MOIS":
                    continue
                b = _bloc(rows, r, c, annee_defaut)
                if b == "metrage":
                    ignores += 1
                elif b:
                    blocs.append(b)
    return blocs, ignores


def _bloc(rows, r0, c0, annee_defaut):
    head, engins, col_total = rows[r0], [], None
    for c in range(c0 + 1, len(head)):
        h = _up(head[c])
        if not h or h == "MOIS":
            break
        if h == "TOTAL":
            col_total = c
            break
        engins.append((c, str(head[c]).strip()[:60]))
    if not engins:
        return None
    titre = ""
    for r in range(r0 - 1, max(-1, r0 - 5), -1):
        for c in range(max(0, c0 - 1), min(len(rows[r]), c0 + len(engins) + 3)):
            if re.search(r"METRAGE|METRE|HEURE", _up(rows[r][c])):
                titre = str(rows[r][c]).strip()
                break
        if titre:
            break
    if re.search(r"METRAGE|METRE", _up(titre)):
        return "metrage"
    lignes, total_fichier = [], None
    for row in rows[r0 + 1:]:
        lab = _up(row[c0]) if c0 < len(row) else ""
        if lab == "TOTAL":
            total_fichier = _nombre(row[col_total]) if col_total is not None and col_total < len(row) else None
            break
        if lab not in MOIS:
            break
        lignes.append((MOIS.index(lab), row))
    if not lignes:
        return None
    annees = re.findall(r"20\d{2}", titre)
    annee = int(annees[-1]) if annees else annee_defaut
    bloc = {"titre": titre, "annee": annee, "valeurs": {}, "alertes": []}
    if not annee:
        return bloc
    # Un mois placé avant JANVIER appartient à l'année précédente.
    jan = next((i for i, l in enumerate(lignes) if l[0] == 0), -1)
    somme = 0.0
    for i, (m, row) in enumerate(lignes):
        an = annee - 1 if 0 < jan and i < jan else annee
        ym = "%d-%02d" % (an, m + 1)
        if an != annee:
            bloc["alertes"].append("%s placé avant janvier : compté en %d." % (MOIS_LONGS[m], an))
        for c, nom in engins:
            v = row[c] if c < len(row) else None
            if _vide(v):
                continue
            n = _nombre(v)
            if n is None or n < 0:
                bloc["alertes"].append("%s, %s : valeur illisible, ignorée (%s)." % (nom, ym, str(v)[:20]))
                continue
            if n > 24 * 31:
                bloc["alertes"].append("%s, %s : %s h, plus que les heures du mois. À vérifier." % (nom, ym, _fr(n)))
            somme += n
            if n > 0:
                bloc["valeurs"][(nom, ym)] = round(bloc["valeurs"].get((nom, ym), 0) + n, 3)
    bloc["somme"] = round(somme, 2)
    if total_fichier is not None and abs(total_fichier - somme) > 0.05:
        bloc["alertes"].append("Le total du fichier affiche %s h, mais la somme des engins donne %s h. La somme est retenue."
                               % (_fr(total_fichier), _fr(somme)))
    return bloc


def _fr(n):
    s = "{:,.2f}".format(n).replace(",", "\u202f").replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


# ---------------------------------------------------------------------------
# Enregistrement
# ---------------------------------------------------------------------------
def _ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS heures_engins (
        engin TEXT NOT NULL, mois TEXT NOT NULL, heures REAL NOT NULL,
        priorite INTEGER DEFAULT 0, taux REAL, devise TEXT DEFAULT 'USD',
        source TEXT DEFAULT '', saisi_par TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (engin, mois))""")


def _saisies(conn, debut, fin):
    """Heures déjà saisies par poste : {(engin, 'AAAA-MM'): heures}."""
    return {(r[0], r[1]): r[2] or 0 for r in conn.execute(
        "SELECT machine_id, substr(entry_date,1,7), SUM(COALESCE(hours_worked,0)) FROM manual_entries "
        "WHERE entry_date >= ? AND entry_date <= ? GROUP BY 1, 2", (debut + "-01", fin + "-31")) if (r[2] or 0) > 0}


def apercu(tid, blocs):
    """Prépare l'écran de contrôle. Les engins sont reliés à la flotte existante."""
    with get_connection(tid) as conn:
        _ensure(conn)
        flotte = {norm(r[0]): r[0] for r in conn.execute("SELECT id FROM machines")}
        vals = {}
        for b in blocs:
            for (nom, ym), h in b["valeurs"].items():
                eid = flotte.get(norm(nom), nom)
                k = (eid, ym)
                if k in vals and abs(vals[k] - h) > 0.005:
                    b["alertes"].append("%s, %s figure deux fois avec des valeurs différentes : %s h gardées." % (eid, ym, _fr(vals[k])))
                    continue
                vals[k] = h
        if not vals:
            return None
        mois = sorted({ym for _e, ym in vals})
        deja = _saisies(conn, mois[0], mois[-1])
    annees = sorted({ym[:4] for ym in mois})
    derniere = annees[-1]
    engins = []
    for eid in sorted({e for e, _ in vals}, key=lambda x: norm(x)):
        par_an = [round(sum(h for (e, ym), h in vals.items() if e == eid and ym[:4] == a), 2) for a in annees]
        existe = norm(eid) in flotte
        actif = par_an[-1] > 0
        engins.append({"id": eid, "par_an": par_an, "existe": existe, "actif": actif, "cocher": not existe and actif})
    return {
        "annees": annees, "derniere": derniere, "engins": engins,
        "totaux": [round(sum(h for (_e, ym), h in vals.items() if ym[:4] == a), 2) for a in annees],
        "conflits": sorted({"%s %s" % k for k in vals if k in deja}),
        "alertes": [a for b in blocs for a in b["alertes"]],
        "donnees": json.dumps([[e, ym, h] for (e, ym), h in sorted(vals.items())], ensure_ascii=False),
    }


def enregistrer(tid, donnees, creer, manager, source, who, priorite=False):
    """donnees : [[engin, 'AAAA-MM', heures]] ; creer : {engin: {modele, capacite}}. Tout ou rien."""
    limite = date.today().strftime("%Y-%m")
    vals = {}
    if not isinstance(donnees, list) or not donnees or len(donnees) > 3000:
        return False, "Aucune heure à enregistrer."
    for x in donnees:
        if not isinstance(x, (list, tuple)) or len(x) != 3:
            return False, "Données invalides : relancez l'analyse du fichier."
        e, ym, h = str(x[0]).strip()[:60], str(x[1]), x[2]
        if not e or not _YM.match(ym) or ym > limite:
            return False, "Mois invalide : %s." % ym[:10]
        if isinstance(h, bool) or not isinstance(h, (int, float)) or not 0 < h <= 10000:
            return False, "Heures invalides : %s, %s." % (e, ym)
        vals[(e, ym)] = float(h)
    with get_connection(tid) as conn:
        _ensure(conn)
        for (e, ym), h in vals.items():
            # Le taux déjà saisi est gardé quand on recharge un mois.
            conn.execute("""INSERT INTO heures_engins (engin, mois, heures, priorite, source, saisi_par) VALUES (?,?,?,?,?,?)
                ON CONFLICT(engin, mois) DO UPDATE SET heures = excluded.heures, priorite = excluded.priorite,
                source = excluded.source, saisi_par = excluded.saisi_par, created_at = CURRENT_TIMESTAMP""",
                         (e, ym, h, 1 if priorite else 0, str(source or "")[:120], who))
    crees = []
    for e, o in (creer or {}).items():
        # Taux 0 : jamais de tarif inventé ; il se règle dans « Contrat à l'heure ».
        if any(k[0] == e for k in vals) and manager.add_machine(e, o.get("modele") or "", "Dumper", o.get("capacite") or 0, 0):
            crees.append(e)
    return True, "%d mois-engin enregistrés.%s" % (len(vals), " Dumpers créés : %s." % ", ".join(crees) if crees else "")


def supprimer_annee(tid, annee):
    with get_connection(tid) as conn:
        _ensure(conn)
        return conn.execute("DELETE FROM heures_engins WHERE mois LIKE ?", ("%d-%%" % int(annee),)).rowcount


def enregistrer_taux(tid, annee, taux, devise):
    """taux : {engin: nombre ou None} pour l'année."""
    dev = devise if devise in DEVISES else "USD"
    with get_connection(tid) as conn:
        _ensure(conn)
        for e, t in taux.items():
            conn.execute("UPDATE heures_engins SET taux = ?, devise = ? WHERE engin = ? AND mois LIKE ?",
                         (t if t and t > 0 else None, dev, e, "%d-%%" % int(annee)))
        conn.execute("UPDATE heures_engins SET devise = ? WHERE mois LIKE ?", (dev, "%d-%%" % int(annee)))


# ---------------------------------------------------------------------------
# Synthèse d'une année
# ---------------------------------------------------------------------------
def _annee(conn, annee):
    """{engin: {mois 1..12: {h, repris, taux}}} pour une année."""
    a, out = str(annee), {}
    sais = _saisies(conn, a + "-01", a + "-12")
    for r in conn.execute("SELECT engin, mois, heures, priorite, taux, devise FROM heures_engins WHERE mois LIKE ?", (a + "-%",)):
        s = sais.get((r[0], r[1]), 0)
        repris = bool(r[3]) or not s
        out.setdefault(r[0], {})[int(r[1][5:])] = {"h": r[2] if repris else s, "repris": repris, "taux": r[4], "devise": r[5]}
    for (e, ym), h in sais.items():
        out.setdefault(e, {}).setdefault(int(ym[5:]), {"h": h, "repris": False, "taux": None, "devise": None})
    return out


def annees_disponibles(tid):
    with get_connection(tid) as conn:
        _ensure(conn)
        a = {r[0] for r in conn.execute("SELECT DISTINCT substr(mois,1,4) FROM heures_engins")}
        a |= {r[0] for r in conn.execute("SELECT DISTINCT substr(entry_date,1,4) FROM manual_entries WHERE COALESCE(hours_worked,0) > 0")}
    return sorted((int(x) for x in a if x and x.isdigit()), reverse=True)


def synthese(tid, annee):
    with get_connection(tid) as conn:
        _ensure(conn)
        cur, prec = _annee(conn, annee), _annee(conn, annee - 1)
        flotte = {r[0] for r in conn.execute("SELECT id FROM machines")}
        srcs = [r[0] for r in conn.execute("SELECT DISTINCT source FROM heures_engins WHERE mois LIKE ? AND source <> ''", ("%d-%%" % annee,))]
    lignes, sans_taux, ca, dev = [], 0.0, 0.0, None
    for e in sorted(cur, key=norm):
        cel = [cur[e].get(m) for m in range(1, 13)]
        tot = sum(c["h"] for c in cel if c)
        taux = next((c["taux"] for c in cel if c and c["taux"]), None)
        dev = dev or next((c["devise"] for c in cel if c and c["devise"]), None)
        # Le taux de l'année s'applique aussi aux mois saisis par poste.
        mt = tot * taux if taux else None
        ca += mt or 0
        sans_taux += 0 if taux else tot
        nb = sum(1 for c in cel if c)
        lignes.append({"id": e, "cellules": cel, "total": tot, "nb": nb, "moyenne": tot / nb if nb else 0,
                       "taux": taux, "ca": mt, "flotte": e in flotte, "repris": any(c and c["repris"] for c in cel)})
    som = lambda d, m: sum(x[m]["h"] for x in d.values() if m in x)  # noqa: E731
    comp, ta, tb = [], 0.0, 0.0
    for m in range(1, 13):
        a, b = som(prec, m), som(cur, m)
        if a and b:
            ta, tb = ta + a, tb + b
        comp.append({"mois": MOIS_COURTS[m - 1], "prec": a or None, "cour": b or None,
                     "ecart": b - a if a and b else None, "pct": (b - a) / a * 100 if a and b else None})
    total = sum(x["total"] for x in lignes)
    return {
        "annee": annee, "mois": MOIS_COURTS, "lignes": lignes, "total": total,
        "par_mois": [som(cur, m) or None for m in range(1, 13)], "nb_engins": len(lignes),
        "moyenne": total / sum(x["nb"] for x in lignes) if lignes else 0,
        "ca": ca if ca else None, "sans_taux": sans_taux, "devise": dev or "USD", "symbole": DEVISES.get(dev or "USD", "$"),
        "repris": any(x["repris"] for x in lignes), "sources": srcs,
        "comparaison": comp if ta else [], "comp_prec": ta, "comp_cour": tb,
        "comp_ecart": tb - ta, "comp_pct": (tb - ta) / ta * 100 if ta else None,
    }
