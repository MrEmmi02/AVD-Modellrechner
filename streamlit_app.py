"""AVD-Steuermodell: Altersvorsorgedepot (AVD) vs. privates ETF-Depot.

Aufbau der Datei
  1. Konstanten (Rechtsgrundlagen an einer Stelle)
  2. Steuerfunktionen (ESt, Soli, Kapitalertragsteuer, § 10a, AVD-Leistungen)
  3. Hilfsfunktionen für ETF-Tranchen (FIFO, Vorabpauschale) und AVD-Töpfe
  4. Modellrechnung ohne Streamlit (Ansparphase, Wiederanlage A–D, Auszahlungsphase)
  5. Streamlit-Oberfläche (Eingaben, Tabellen, Diagramme)

Die Rechenteile (1–4) greifen nicht auf Streamlit zu und können deshalb
unabhängig von der Oberfläche getestet werden.
"""
import math
from dataclasses import dataclass, field
from types import SimpleNamespace

import pandas as pd
import altair as alt
import streamlit as st

# =============================================================================
# 1. Konstanten
# =============================================================================
# Einkommensteuertarif § 32a Abs. 1 EStG, Tarifstand 2026 (Einzelveranlagung).
# Für künftige Modelljahre wird dieser Tarif konstant gehalten; das ist keine
# Prognose künftiger Gesetzesänderungen.
GRUNDFREIBETRAG = 12348
TARIFZONE_2_ENDE = 17799
TARIFZONE_3_ENDE = 69878
TARIFZONE_4_ENDE = 277825

# Solidaritätszuschlag (§§ 3, 4 SolzG 1995), Einzelveranlagung.
SOLI_SATZ = 0.055
SOLI_FREIGRENZE = 20350
SOLI_MILDERUNG = 0.119

# Abgeltungsteuer (§ 32d Abs. 1 EStG) zuzüglich Soli.
ABGELTUNG_SATZ = 0.25
ABGELTUNG_INKL_SOLI = ABGELTUNG_SATZ * (1 + SOLI_SATZ)

# Altersvorsorgedepot (Reform der privaten Altersvorsorge, Fassung ab 2027).
FOERDER_EIGENBEITRAG_MAX = 1800.0   # § 10a Abs. 1 EStG: geförderte Eigenbeiträge p. a.
MINDESTEIGENBEITRAG = 120.0         # Mindesteigenbeitrag für Zulagen p. a.
GRUNDZULAGE_STUFE_1 = 360.0         # bis hierhin 50 % Grundzulage
GRUNDZULAGE_STUFE_2 = 1440.0        # weitere Beiträge bis 1.800 € mit 25 % Grundzulage
KINDERZULAGE_MAX = 300.0            # Kinderzulage je Kind: 1:1 bis 300 € p. a.
BERUFSEINSTEIGERBONUS = 200.0       # einmalig bei Vertragsbeginn vor dem 25. Lebensjahr
BONUS_ALTERSGRENZE = 25
VERTRAGSGRENZE_JAHR = 6840.0        # maximaler Jahresbeitrag im AVD
VERTRAGSGRENZE_MONAT = VERTRAGSGRENZE_JAHR / 12   # 570 €

# Hälftiger Ansatz ungeförderter Erträge (§ 22 Nr. 5 Satz 2 Buchst. c i. V. m.
# § 20 Abs. 1 Nr. 6 Satz 2 EStG): mindestens 12 Vertragsjahre und Alter 62.
HAELFTIG_VERTRAGSJAHRE = 12
HAELFTIG_ALTER = 62

# Investmentsteuer: Basisertrag = 70 % des Basiszinses (§ 18 Abs. 1 InvStG).
BASISERTRAG_FAKTOR = 0.7

EXTERNE_LIQUIDITAET = "Externe Liquidität"
ETF_VERKAUF = "ETF-Anteile verkaufen"
SZENARIEN = ["A – Ansammeln ohne Verzinsung", "B – Tagesgeld",
             "C – Privater ETF", "D – Wiederanlage im AVD"]


class ModellFehler(ValueError):
    """Interne Plausibilitätsprüfung der Modellrechnung ist fehlgeschlagen."""


def pruefe(bedingung, meldung):
    if not bedingung:
        raise ModellFehler(meldung)


def addiere(a, b):
    return [x + y for x, y in zip(a, b)]


# =============================================================================
# 2. Steuerfunktionen
# =============================================================================
def est_pur(zve):
    """Tarifliche Einkommensteuer nach § 32a Abs. 1 EStG (Tarifstand 2026)."""
    x = math.floor(max(0, zve))
    if x <= GRUNDFREIBETRAG:
        t = 0
    elif x <= TARIFZONE_2_ENDE:
        y = (x - GRUNDFREIBETRAG) / 10000
        t = (914.51 * y + 1400) * y
    elif x <= TARIFZONE_3_ENDE:
        z = (x - TARIFZONE_2_ENDE) / 10000
        t = (173.10 * z + 2397) * z + 1034.87
    elif x <= TARIFZONE_4_ENDE:
        t = .42 * x - 11135.63
    else:
        t = .45 * x - 19470.38
    return max(0, math.floor(t))


def soli_auf_est(einkommensteuer):
    """Solidaritätszuschlag mit Freigrenze und Milderungszone (Einzelveranlagung)."""
    e = max(0.0, einkommensteuer)
    if e <= SOLI_FREIGRENZE:
        return 0.0
    return min(SOLI_SATZ * e, SOLI_MILDERUNG * (e - SOLI_FREIGRENZE))


def est(zve):
    """Einkommensteuer einschließlich Solidaritätszuschlag."""
    e = est_pur(zve)
    return e + soli_auf_est(e)


def grenz(zve):
    """Grenzsteuersatz (ohne Soli) über die nächsten 100 €."""
    return (est_pur(zve + 100) - est_pur(zve)) / 100


def kapitalsteuer_basis(basis, zve, guenstiger):
    """Steuer auf Kapitalerträge (nach Pauschbetrag und Teilfreistellung).
    Mit Günstigerprüfung (§ 32d Abs. 6 EStG): Minimum aus Abgeltungsteuer und
    tariflicher Mehrsteuer, jeweils inklusive Soli."""
    b = max(0.0, basis)
    abgeltung = b * ABGELTUNG_INKL_SOLI
    if not guenstiger or b == 0:
        return abgeltung
    tarif = max(0.0, est(zve + b) - est(zve))
    return min(abgeltung, tarif)


def steuer_aufteilung(basis, zve, guenstiger):
    """Zerlegt die Kapitalertragsteuer in (ESt, Soli auf ESt, KapESt, Soli auf KapESt)."""
    b = max(0.0, basis)
    flat = b * ABGELTUNG_INKL_SOLI
    pure = max(0.0, est_pur(zve + b) - est_pur(zve))
    sol = max(0.0, soli_auf_est(est_pur(zve + b)) - soli_auf_est(est_pur(zve)))
    if guenstiger and pure + sol < flat - 1e-8:
        return (pure, sol, 0.0, 0.0)
    return (0.0, 0.0, b * ABGELTUNG_SATZ, b * ABGELTUNG_SATZ * SOLI_SATZ)


def steuer_aufteilung_delta(neu_basis, alte_basis, zve, guenstiger):
    a = steuer_aufteilung(neu_basis, zve, guenstiger)
    b = steuer_aufteilung(alte_basis, zve, guenstiger)
    return tuple(x - y for x, y in zip(a, b))


def etf_steuerrechnung(gewinn, freistellungsfaktor, freibetrag, vorher_basis, zve, guenstiger):
    """Zusätzliche Steuer auf einen ETF-Ertrag, nachdem im selben Jahr bereits
    `vorher_basis` versteuert wurde. Rückgabe: (Steuer, verbrauchter Pauschbetrag)."""
    steuerpflichtig = max(0.0, gewinn) * freistellungsfaktor
    verbleibend = max(0.0, steuerpflichtig - freibetrag)
    steuer = (kapitalsteuer_basis(vorher_basis + verbleibend, zve, guenstiger)
              - kapitalsteuer_basis(vorher_basis, zve, guenstiger))
    return steuer, min(freibetrag, steuerpflichtig)


def zulagen_jahr(jahresbeitrag, aktive_kinder):
    """Grund- und Kinderzulage eines Beitragsjahres (ohne Berufseinsteigerbonus).
    Rückgabe: (Grundzulage, Kinderzulage)."""
    b = min(jahresbeitrag, FOERDER_EIGENBEITRAG_MAX)
    if b < MINDESTEIGENBEITRAG:
        return 0.0, 0.0
    grund = (.5 * min(b, GRUNDZULAGE_STUFE_1)
             + .25 * min(max(b - GRUNDZULAGE_STUFE_1, 0), GRUNDZULAGE_STUFE_2))
    kind = aktive_kinder * min(b, KINDERZULAGE_MAX)
    return grund, kind


def aktive_kinder(kinder, jahr):
    """Anzahl Kinder mit Kinderzulagenanspruch im Beitragsjahr `jahr` (0 = erstes Jahr)."""
    return sum(1 for alter, bis in kinder if alter + jahr < bis and alter + jahr + 1 > 0)


def steuerbonus_10a(zve, eigenbeitrag_jahr, zulage):
    """Günstigerprüfung nach § 10a Abs. 1 und 2 EStG (Fassung ab 2027).
    Abzugsvolumen: Eigenbeiträge bis 1.800 EUR zuzüglich maßgeblicher Zulage.
    Ob der Abzug günstiger ist, wird auf Ebene der tariflichen Einkommensteuer
    entschieden. Wird er gewährt, erhöht sich die tarifliche ESt um den
    Zulageanspruch (§ 2 Abs. 6 Satz 2 EStG); der Solidaritätszuschlag bemisst
    sich nach dieser erhöhten Einkommensteuer (§ 3 SolzG 1995).
    Rückgabe: (zusätzliche Steuererstattung, Sonderausgabenabzug, Abzug gewährt)."""
    sa = min(max(0.0, eigenbeitrag_jahr), FOERDER_EIGENBEITRAG_MAX) + max(0.0, zulage)
    e_ohne = est_pur(zve)
    e_mit = est_pur(max(0.0, zve - sa))
    if e_ohne - e_mit <= zulage:
        return 0.0, sa, False
    belastung_ohne = e_ohne + soli_auf_est(e_ohne)
    belastung_mit = e_mit + zulage + soli_auf_est(e_mit + zulage)
    return max(0.0, belastung_ohne - belastung_mit), sa, True


def faktor_unge(vertragsjahre, alter):
    """Faktor für den ungeförderten Ertrag: 0,5 bei erfüllter 12/62-Regel, sonst 1,0."""
    erfuellt = vertragsjahre >= HAELFTIG_VERTRAGSJAHRE - 1e-9 and alter >= HAELFTIG_ALTER - 1e-9
    return 0.5 if erfuellt else 1.0


def faktor_mittel(ansparjahre, rentenalter, von_monat, bis_monat):
    """Durchschnittlicher Faktor über die Auszahlungsmonate von_monat..bis_monat."""
    if bis_monat < von_monat:
        return faktor_unge(ansparjahre, rentenalter)
    f = [faktor_unge(ansparjahre + m / 12, rentenalter + m / 12)
         for m in range(von_monat, bis_monat + 1)]
    return sum(f) / len(f)


def avd_bmg(gefoerdert, ungefoerdert, ungefoerderte_einlagen, faktor):
    """Steuerpflichtiger Betrag der AVD-Leistungen: geförderter Teil voll,
    positiver ungeförderter Unterschiedsbetrag mit Faktor 0,5 bzw. 1,0.
    Keine Ertragsanteilsbesteuerung einer Leibrente (beim AVD nicht vorgesehen)."""
    gewinn = max(0.0, ungefoerdert - ungefoerderte_einlagen)
    return max(0.0, gefoerdert) + faktor * gewinn


def avd_steuer(gefoerdert, ungefoerdert, ungefoerderte_einlagen, jahre, zve, faktor):
    """Vereinfachte Stichtagsbewertung: gleichmäßige Entnahme ohne Rendite über
    `jahre`, tarifliche Mehrsteuer gegenüber dem zvE ohne AVD."""
    bmg = avd_bmg(gefoerdert, ungefoerdert, ungefoerderte_einlagen, faktor)
    return (est(zve + bmg / jahre) - est(zve)) * jahre


# =============================================================================
# 3. Hilfsfunktionen: ETF-Tranchen und AVD-Töpfe
# =============================================================================
# Eine ETF-Tranche ist eine Liste:
# [Anteile, Anschaffungskosten, bereits angesetzte VAP, noch nicht zugeflossene VAP,
#  Referenzkurs zu Beginn des Kalenderjahres, zeitanteiliges Basiszins-Gewicht]
def annuity(capital, n, r):
    if capital <= 0 or n <= 0:
        return 0.0
    if abs(r) < 1e-12:
        return capital / n
    return capital * r / (1 - (1 + r) ** (-n))


def fifo_sale(lots, price, amount):
    """FIFO-Anteilsverkauf; steuerliche Basis inkl. bereits angesetzter VAP.
    Rückgabe: Veräußerungsgewinn. Die Tranchenliste wird verändert."""
    units = amount / price if price > 0 else 0.0
    profit = 0.0
    while units > 1e-9 and lots:
        lot = lots[0]
        take = min(units, lot[0])
        ratio = take / lot[0]
        profit += take * price - ratio * (lot[1] + lot[2])
        lot[0] -= take
        lot[1] *= 1 - ratio
        lot[2] *= 1 - ratio
        lot[3] *= 1 - ratio
        units -= take
        if lot[0] < 1e-9:
            lots.pop(0)
    return profit


def realize_pending_vap(lots):
    """VAP des Vorjahres gilt am ersten Werktag des Folgejahres als zugeflossen."""
    due = sum(lot[3] for lot in lots)
    for lot in lots:
        lot[2] += lot[3]
        lot[3] = 0.0
    return due


def accrue_vap(lots, end_price, base_rate):
    """VAP am Jahresende je gehaltener Tranche (§ 18 InvStG): Basisertrag
    = Referenzkurs × Basiszins × 70 %, begrenzt auf den Wertzuwachs,
    zeitanteilig bei unterjährigem Erwerb."""
    total = 0.0
    for lot in lots:
        units, _, _, _, reference_price, weight = lot
        base = units * reference_price * base_rate * BASISERTRAG_FAKTOR
        appreciation = max(0.0, units * (end_price - reference_price))
        amount = min(max(0.0, base), appreciation) * weight
        lot[3] += amount
        total += amount
    return total


def vap_finanzierungsverkauf(lots, preis, depotwert, steuer_vap, freistellungsfaktor,
                             rest_pauschbetrag, basis_jahr, zve, guenstiger):
    """Verkauf von ETF-Anteilen (FIFO), um die VAP-Steuer zu bezahlen.
    Der Bruttoverkauf wird iterativ so bestimmt, dass er auch die Steuer auf den
    Gewinn aus diesem Verkauf deckt. Wird für das private ETF-Depot und für
    Szenario C gemeinsam verwendet.
    Rückgabe: (Bruttoverkauf, Steuer auf den Verkauf, zusätzliche steuerpflichtige
    Basis, verbleibender Pauschbetrag)."""
    brutto = min(depotwert, steuer_vap)
    for _ in range(50):
        gewinn = fifo_sale([l.copy() for l in lots], preis, brutto)
        steuer, _ = etf_steuerrechnung(gewinn, freistellungsfaktor, rest_pauschbetrag,
                                       basis_jahr, zve, guenstiger)
        neu = min(depotwert, steuer_vap + steuer)
        konvergiert = abs(neu - brutto) < 1e-7
        brutto = neu
        if konvergiert:
            break
    gewinn = fifo_sale(lots, preis, brutto)
    steuer, _ = etf_steuerrechnung(gewinn, freistellungsfaktor, rest_pauschbetrag,
                                   basis_jahr, zve, guenstiger)
    steuerpflichtig = max(0.0, gewinn) * freistellungsfaktor
    return (brutto, steuer, max(0.0, steuerpflichtig - rest_pauschbetrag),
            max(0.0, rest_pauschbetrag - steuerpflichtig))


# Ein AVD-Topf ist eine Liste: [gefördertes Kapital, ungefördertes Kapital,
# ungeförderte Eigenbeiträge (steuerliche Basis)].
def avd_take(pot, amount, faktor):
    """Entnahme anteilig aus beiden Töpfen; Rückgabe: steuerpflichtiger Betrag."""
    total = pot[0] + pot[1]
    if total <= 0:
        return 0.0
    amount = min(total, max(0.0, amount))
    funded = amount * pot[0] / total
    unfunded = amount - funded
    basis_used = pot[2] * unfunded / pot[1] if pot[1] > 0 else 0.0
    pot[0] = max(0.0, pot[0] - funded)
    pot[1] = max(0.0, pot[1] - unfunded)
    pot[2] = max(0.0, pot[2] - basis_used)
    return funded + faktor * max(0.0, unfunded - basis_used)


def pot_net(pot, months, zve, faktor):
    """Hypothetischer Netto-Restwert eines AVD-Topfs ohne künftige Rendite."""
    if months <= 0:
        return 0.0
    return max(0.0, pot[0] + pot[1] - avd_steuer(*pot, months / 12, zve, faktor))


# =============================================================================
# 4. Modellrechnung (ohne Streamlit)
# =============================================================================
@dataclass
class Eingaben:
    beitrag: float                  # monatlicher Eigenbeitrag
    rendite: float                  # Jahresrendite Ansparphase in %
    start: int                      # Alter bei AVD-Beginn
    rente: int                      # Rentenbeginn
    ende: int                       # Auszahlung bis Alter
    rendite_rente: float            # Jahresrendite Auszahlungsphase in %
    zve_anspar: float
    zve_rente: float
    guenstiger_an: bool             # Günstigerprüfung § 32d Abs. 6 EStG
    teilfreistellung_prozent: int
    verfuegbar: float               # verfügbarer Sparer-Pauschbetrag
    vap_an: bool
    finanzierung: str
    basiszins: float                # als Dezimalzahl, z. B. 0.032
    wiederanlage: str               # Szenario A–D (Anzeige)
    tageszins: float                # als Dezimalzahl
    kinder: list = field(default_factory=list)   # [(Alter bei Beginn, Anspruch bis Alter)]

    @property
    def freistellungsfaktor(self):
        return 1 - self.teilfreistellung_prozent / 100

    @property
    def jahre(self):
        return self.rente - self.start

    @property
    def auszahljahre(self):
        return self.ende - self.rente

    @property
    def extern(self):
        return self.finanzierung == EXTERNE_LIQUIDITAET

    @property
    def faktor_stichtag(self):
        """Faktor für ungeförderte Erträge bei Stichtagsbewertung zum Rentenbeginn."""
        return faktor_unge(self.jahre, self.rente)


def berechne_ansparphase(p: Eingaben):
    """Monatliche Ansparphase von AVD und privatem ETF-Depot."""
    tf, zve, g = p.freistellungsfaktor, p.zve_anspar, p.guenstiger_an
    r = (1 + p.rendite / 100) ** (1 / 12) - 1
    jahresbeitrag_gefoerdert = min(p.beitrag * 12, FOERDER_EIGENBEITRAG_MAX)

    av = etf = zulagen = extra_steuer = 0.0
    av_gefoerdert = av_ungefoerdert = av_ungefoerderte_einlagen = 0.0
    vap_gesamt = steuer_vap_gesamt = verkaufssteuer_finanzierung = 0.0
    steuer_abgeflossen = externe_steuer_fiktiv = steuer_verkauf = 0.0
    etf_teile = [0.0] * 4
    etf_verkauf_teile = (0.0,) * 4
    verlauf, vap_jahresdaten = [], []
    etf_lots, etf_preis = [], 1.0

    for j in range(p.jahre):
        # Opportunitätskosten: extern gezahlte Steuer könnte zum ETF-Satz angelegt werden.
        externe_steuer_fiktiv *= 1 + p.rendite / 100

        # --- Jahresbeginn: VAP des Vorjahres fließt zu und wird versteuert ---
        vap_zufluss = realize_pending_vap(etf_lots)
        steuer_vap_aktuell, verbrauch = etf_steuerrechnung(vap_zufluss, tf, p.verfuegbar, 0.0, zve, g)
        steuer_vap_gesamt += steuer_vap_aktuell
        if p.extern:
            externe_steuer_fiktiv += steuer_vap_aktuell
        basis_jahr = max(0.0, vap_zufluss * tf - p.verfuegbar)
        etf_teile = addiere(etf_teile, steuer_aufteilung(basis_jahr, zve, g))
        rest_pb = max(0.0, p.verfuegbar - verbrauch)

        steuer_durch_verkauf = 0.0
        if not p.extern and steuer_vap_aktuell > 0 and etf > 0:
            brutto, steuer_durch_verkauf, basis_verkauf, rest_pb = vap_finanzierungsverkauf(
                etf_lots, etf_preis, etf, steuer_vap_aktuell, tf, rest_pb, basis_jahr, zve, g)
            etf = max(0.0, etf - brutto)
            verkaufssteuer_finanzierung += steuer_durch_verkauf
            etf_teile = addiere(etf_teile, steuer_aufteilung_delta(basis_jahr + basis_verkauf, basis_jahr, zve, g))
            basis_jahr += basis_verkauf
            steuer_abgeflossen += steuer_vap_aktuell + steuer_durch_verkauf

        # § 18 Abs. 1 InvStG: Basisertrag bezieht sich auf den Rücknahmepreis zu
        # Beginn des Kalenderjahres, auch für unterjährig erworbene Anteile.
        for lot in etf_lots:
            lot[4] = etf_preis
            lot[5] = 1.0
        preis_jahresbeginn = etf_preis

        # --- 12 Monate: Beiträge und Rendite ---
        gefoerderte_einlagen_jahr = 0.0
        for monat in range(1, 13):
            # Jahresfördergrenze 1.800 €: monatliche Zuordnung bis zur Grenze.
            monat_gefoerdert = min(p.beitrag, max(0.0, FOERDER_EIGENBEITRAG_MAX - gefoerderte_einlagen_jahr))
            monat_ungefoerdert = p.beitrag - monat_gefoerdert
            gefoerderte_einlagen_jahr += monat_gefoerdert
            av_gefoerdert = av_gefoerdert * (1 + r) + monat_gefoerdert
            av_ungefoerdert = av_ungefoerdert * (1 + r) + monat_ungefoerdert
            av_ungefoerderte_einlagen += monat_ungefoerdert
            etf_preis *= 1 + r
            etf = etf * (1 + r) + p.beitrag
            if p.beitrag > 0:
                etf_lots.append([p.beitrag / etf_preis, p.beitrag, 0.0, 0.0,
                                 preis_jahresbeginn, (13 - monat) / 12])

        # --- Zulagen und § 10a-Günstigerprüfung ---
        grund, kind = zulagen_jahr(p.beitrag * 12, aktive_kinder(p.kinder, j))
        bonus = (BERUFSEINSTEIGERBONUS if j == 0 and p.start < BONUS_ALTERSGRENZE
                 and jahresbeitrag_gefoerdert >= MINDESTEIGENBEITRAG else 0)
        z = grund + kind + bonus
        av_gefoerdert += z
        av = av_gefoerdert + av_ungefoerdert
        zulagen += z
        # § 10a Abs. 1 Satz 6 EStG ab 2027: Der Berufseinsteigerbonus erhöht weder
        # die Abzugsbasis noch den maßgeblichen Zulageanspruch.
        zulage_guenstiger = grund + kind
        steuerbonus, sonderausgaben, abzug_gewaehrt = steuerbonus_10a(zve, jahresbeitrag_gefoerdert, zulage_guenstiger)
        if abzug_gewaehrt:
            steuerersparnis_vor_anrechnung = steuerbonus + zulage_guenstiger
            zve_avd_alternative = max(0.0, zve - sonderausgaben)
        else:
            steuerersparnis_vor_anrechnung = est(zve) - est(max(0, zve - sonderausgaben))
            zve_avd_alternative = zve
        extra_steuer += steuerbonus

        # --- Jahresende: VAP je Tranche und fiktive Veräußerung des ETF ---
        vap_aktuell = accrue_vap(etf_lots, etf_preis, p.basiszins) if p.vap_an else 0.0
        vap_gesamt += vap_aktuell
        kostenbasis_etf = sum(lot[1] for lot in etf_lots)
        vap_bereits_angesetzt = sum(lot[2] for lot in etf_lots)
        # Die VAP dieses Jahres fließt erst im Folgejahr zu und mindert den Gewinn noch nicht.
        gewinn_etf = max(0.0, etf - kostenbasis_etf - vap_bereits_angesetzt)
        steuer_verkauf, _ = etf_steuerrechnung(gewinn_etf, tf, rest_pb, basis_jahr, zve, g)
        etf_verkauf_teile = steuer_aufteilung_delta(
            basis_jahr + max(0.0, gewinn_etf * tf - rest_pb), basis_jahr, zve, g)
        etf_netto = etf - (externe_steuer_fiktiv if p.extern else 0) - steuer_verkauf

        verlauf.append({"Alter": p.start + j + 1, "AVD brutto": av, "ETF brutto": etf, "ETF netto": etf_netto,
                        "AVD gefördert": av_gefoerdert, "AVD ungefördert": av_ungefoerdert,
                        "AVD ungeförderte Einlagen": av_ungefoerderte_einlagen,
                        "Grundzulage": grund, "Kinderzulage": kind, "Berufseinsteigerbonus": bonus,
                        "Steuerersparnis vor Anrechnung": steuerersparnis_vor_anrechnung,
                        "Angerechnete Zulagen": zulage_guenstiger,
                        "Sonderausgabenabzug": sonderausgaben,
                        "Zusätzlicher Steuerbonus": steuerbonus,
                        "Gesamtförderung": z + steuerbonus,
                        "zvE AVD-Alternative": zve_avd_alternative})
        vap_jahresdaten.append({"Ansparjahr": j + 1, "Alter": p.start + j + 1,
                                "Vorabpauschale des Jahres": vap_aktuell,
                                "Steuer auf VAP des Vorjahres": steuer_vap_aktuell,
                                "Steuer auf Finanzierungsverkauf": steuer_durch_verkauf,
                                "Genutzter Pauschbetrag": verbrauch,
                                "ETF netto bei Verkauf": etf_netto})

    return SimpleNamespace(
        av=av, etf=etf, zulagen=zulagen, extra_steuer=extra_steuer,
        av_gefoerdert=av_gefoerdert, av_ungefoerdert=av_ungefoerdert,
        av_ungefoerderte_einlagen=av_ungefoerderte_einlagen,
        vap_gesamt=vap_gesamt, steuer_vap_gesamt=steuer_vap_gesamt,
        verkaufssteuer_finanzierung=verkaufssteuer_finanzierung,
        steuer_abgeflossen=steuer_abgeflossen, externe_steuer_fiktiv=externe_steuer_fiktiv,
        steuer_verkauf=steuer_verkauf, etf_teile=etf_teile, etf_verkauf_teile=etf_verkauf_teile,
        etf_lots=etf_lots, etf_preis=etf_preis,
        kostenbasis_etf=kostenbasis_etf, vap_bereits_angesetzt=vap_bereits_angesetzt,
        etf_netto=etf - steuer_verkauf - (externe_steuer_fiktiv if p.extern else 0),
        verlauf=verlauf, vap_jahresdaten=vap_jahresdaten)


def berechne_wiederanlage(p: Eingaben, a):
    """Vier Varianten für die zusätzliche Steuererstattung aus § 10a.
    Die Erstattung aus Jahr j wird erst in Jahr j+1 angelegt.
    A: unverzinst | B: Tagesgeld | C: privater ETF | D: zusätzlich ins AVD."""
    tf, g, verlauf = p.freistellungsfaktor, p.guenstiger_an, a.verlauf
    faktor = p.faktor_stichtag
    wachstum = 1 + p.rendite / 100
    konten = {"A": 0.0, "B": 0.0, "C": 0.0, "D_gefoerdert": 0.0, "D_ungefoerdert": 0.0, "D_extern": 0.0}
    einlagen = {"A": 0.0, "B": 0.0, "C": 0.0, "D_gefoerdert": 0.0, "D_ungefoerdert": 0.0}
    c_lots, c_price = [], 1.0
    c_vap_alt = 0.0
    c_vap_teile = [0.0] * 4
    b_teile = [0.0] * 4
    d_zulagen = d_steuerbonus_naechstes_jahr = 0.0
    d_hinweis_extern = False
    verlauf_szenarien = []
    # Eigenbeiträge des regulären AVD, die bereits auf die Fördergrenze angerechnet sind.
    regulaer = min(FOERDER_EIGENBEITRAG_MAX, p.beitrag * 12)
    d_vertragsraum = max(0.0, VERTRAGSGRENZE_JAHR - p.beitrag * 12)

    for j, v in enumerate(verlauf):
        zve_j = v["zvE AVD-Alternative"]
        # --- Rendite auf das Kapital zum Jahresbeginn ---
        b_vorher = konten["B"]
        c_price *= wachstum
        konten["B"] *= 1 + p.tageszins
        konten["C"] *= wachstum
        konten["D_gefoerdert"] *= wachstum
        konten["D_ungefoerdert"] *= wachstum

        # --- B: Zinsen mit eigenem Pauschbetrag der AVD-Alternative ---
        b_basis = max(0.0, b_vorher * p.tageszins - p.verfuegbar)
        b_teile = addiere(b_teile, steuer_aufteilung(b_basis, zve_j, g))
        konten["B"] -= kapitalsteuer_basis(b_basis, zve_j, g)

        # --- C: VAP des Vorjahres je Tranche, Steuer per FIFO-Verkauf finanziert ---
        c_due = realize_pending_vap(c_lots) if p.vap_an else 0.0
        c_basis = max(0.0, c_due * tf - p.verfuegbar)
        c_vap_teile = addiere(c_vap_teile, steuer_aufteilung(c_basis, zve_j, g))
        c_tax = kapitalsteuer_basis(c_basis, zve_j, g)
        c_rest_pb = max(0.0, p.verfuegbar - c_due * tf)
        c_basis_jahr = c_basis
        if c_tax > 0 and c_lots:
            brutto, _, basis_verkauf, c_rest_pb = vap_finanzierungsverkauf(
                c_lots, c_price, konten["C"], c_tax, tf, c_rest_pb, c_basis, zve_j, g)
            c_basis_jahr += basis_verkauf
            konten["C"] -= brutto
        for lot in c_lots:
            lot[4] = c_price / wachstum
            lot[5] = 1.0
        konten["C"] = sum(l[0] * c_price for l in c_lots)

        # --- Anlage der Erstattung des Vorjahres ---
        if j > 0:
            erstattung = verlauf[j - 1]["Zusätzlicher Steuerbonus"]
            for k in ("A", "B", "C"):
                konten[k] += erstattung
                einlagen[k] += erstattung
            if erstattung > 0 and c_price > 0:
                c_lots.append([erstattung / c_price, erstattung, 0.0, 0.0, c_price, 1.0])

            # D: zuerst freies Förderbudget bis 1.800 €, Rest ungefördert,
            # Überschuss über die Vertragsgrenze unverzinst außerhalb des AVD.
            d_einzahlung = erstattung + d_steuerbonus_naechstes_jahr
            if d_einzahlung > d_vertragsraum:
                konten["D_extern"] += d_einzahlung - d_vertragsraum
                d_einzahlung = d_vertragsraum
                d_hinweis_extern = True
            gef = min(d_einzahlung, max(0.0, FOERDER_EIGENBEITRAG_MAX - regulaer))
            unge = d_einzahlung - gef
            # Zusätzliche Grund- und Kinderzulage aus der höheren geförderten Einzahlung.
            n_kinder = aktive_kinder(p.kinder, j)
            g_neu, k_neu = zulagen_jahr(regulaer + gef, n_kinder)
            g_alt, k_alt = zulagen_jahr(regulaer, n_kinder)
            zusatz_zulage = max(0.0, g_neu - g_alt) + (k_neu - k_alt)
            # Günstigerprüfung für die gesamten Beiträge des Jahres neu durchführen.
            # Die Differenz kann negativ sein (höhere Zulage verdrängt Steuererstattung).
            alte_zulage = v["Grundzulage"] + v["Kinderzulage"]
            bonus_gesamt_neu, _, _ = steuerbonus_10a(p.zve_anspar, regulaer + gef, alte_zulage + zusatz_zulage)
            d_steuerbonus_naechstes_jahr = bonus_gesamt_neu - v["Zusätzlicher Steuerbonus"]
            konten["D_gefoerdert"] += gef + zusatz_zulage
            konten["D_ungefoerdert"] += unge
            einlagen["D_gefoerdert"] += gef
            einlagen["D_ungefoerdert"] += unge
            d_zulagen += zusatz_zulage

        # --- Interne Plausibilitätsprüfungen ---
        pruefe(abs(konten["C"] - sum(l[0] * c_price for l in c_lots)) < 0.01 + 1e-8 * max(1, konten["C"]),
               "Szenario C: Tranchensumme weicht vom Depot ab")
        pruefe(all(l[0] >= -1e-8 and l[1] >= -1e-8 and l[2] >= -1e-8 for l in c_lots),
               "Szenario C: negative Tranche")
        pruefe(einlagen["D_gefoerdert"] >= -1e-8 and einlagen["D_ungefoerdert"] >= -1e-8,
               "Szenario D: negative Beitragsbasis")

        # --- Jahresende: Stichtagsbewertung aller Varianten ---
        if p.vap_an:
            accrue_vap(c_lots, c_price, p.basiszins)
        c_vap_alt = sum(l[2] for l in c_lots)
        c_gewinn = max(0.0, konten["C"] - sum(l[1] for l in c_lots) - c_vap_alt)
        # Fiktive Veräußerung im selben Kalenderjahr: nur der Rest-Pauschbetrag.
        c_schluss_basis = max(0.0, c_gewinn * tf - c_rest_pb)
        c_steuer = (kapitalsteuer_basis(c_basis_jahr + c_schluss_basis, zve_j, g)
                    - kapitalsteuer_basis(c_basis_jahr, zve_j, g))
        # D: gemeinsame progressive Besteuerung mit dem regulären AVD.
        basis_bmg = avd_bmg(v["AVD gefördert"], v["AVD ungefördert"], v["AVD ungeförderte Einlagen"], faktor)
        zusammen_bmg = avd_bmg(v["AVD gefördert"] + konten["D_gefoerdert"],
                               v["AVD ungefördert"] + konten["D_ungefoerdert"],
                               v["AVD ungeförderte Einlagen"] + einlagen["D_ungefoerdert"], faktor)
        d_mehrsteuer = (est(p.zve_rente + zusammen_bmg / p.auszahljahre)
                        - est(p.zve_rente + basis_bmg / p.auszahljahre)) * p.auszahljahre
        d_netto = konten["D_gefoerdert"] + konten["D_ungefoerdert"] + konten["D_extern"] - d_mehrsteuer
        basis_netto = v["AVD brutto"] - avd_steuer(v["AVD gefördert"], v["AVD ungefördert"],
                                                   v["AVD ungeförderte Einlagen"], p.auszahljahre,
                                                   p.zve_rente, faktor)
        verlauf_szenarien.append({"Alter": v["Alter"], "AVD ohne": basis_netto,
                                  "A": basis_netto + konten["A"], "B": basis_netto + konten["B"],
                                  "C": basis_netto + konten["C"] - c_steuer, "D": basis_netto + d_netto,
                                  "ETF": v["ETF netto"]})

    return SimpleNamespace(
        konten=konten, einlagen=einlagen, c_lots=c_lots, c_price=c_price, c_vap_alt=c_vap_alt,
        c_vap_teile=c_vap_teile, b_teile=b_teile, d_zulagen=d_zulagen, d_hinweis_extern=d_hinweis_extern,
        c_schluss_teile=steuer_aufteilung_delta(c_basis_jahr + c_schluss_basis, c_basis_jahr, zve_j, g),
        verlauf_szenarien=verlauf_szenarien)


def berechne_auszahlungsphase(p: Eingaben, a, w, szenario_key):
    """Monatlicher Auszahlungsplan: feste Bruttoentnahme je Depot (Annuität);
    Steuern werden jahresweise berechnet und mindern die verfügbare Auszahlung."""
    tf, g, zve = p.freistellungsfaktor, p.guenstiger_an, p.zve_rente
    n_monate = p.auszahljahre * 12
    r_rente = (1 + p.rendite_rente / 100) ** (1 / 12) - 1

    # AVD ohne (pot0) und mit (pot1) Wiederanlage; pot1 enthält bei D das zusätzliche Kapital.
    pot0 = [a.av_gefoerdert, a.av_ungefoerdert, a.av_ungefoerderte_einlagen]
    pot1 = pot0.copy()
    if szenario_key == "D":
        pot1[0] += w.konten["D_gefoerdert"]
        pot1[1] += w.konten["D_ungefoerdert"]
        pot1[2] += w.einlagen["D_ungefoerdert"]
    # Zusätzliches Kapital außerhalb des AVD (A, B, C bzw. Überschuss bei D).
    extra = w.konten[szenario_key] if szenario_key != "D" else w.konten["D_extern"]
    ist_c = szenario_key == "C"
    c_lots = [l.copy() for l in w.c_lots] if ist_c else []
    c_preis = w.c_price
    extra_basis = sum(l[1] + l[2] for l in c_lots) if ist_c else 0.0

    rate0 = annuity(a.av, n_monate, r_rente)
    rate1 = annuity(pot1[0] + pot1[1], n_monate, r_rente)
    rate_etf = annuity(a.etf, n_monate, r_rente)
    if szenario_key == "B":
        r_extra = (1 + p.tageszins) ** (1 / 12) - 1
    elif szenario_key == "C":
        r_extra = r_rente
    else:
        r_extra = 0.0
    rate_extra = annuity(extra, n_monate, r_extra)

    etf_lots = [l.copy() for l in a.etf_lots]
    preis = a.etf_preis
    etf_balance = a.etf
    brutto_auszahlung, netto_auszahlung, jahrestabelle = [], [], []
    gp_ersparnis_etf = gp_ersparnis_zusatz = 0.0

    for year in range(p.auszahljahre):
        # --- Jahresbeginn: VAP des Vorjahres fließt zu, neue Referenzkurse ---
        vap_due = realize_pending_vap(etf_lots)
        c_due = realize_pending_vap(c_lots) if ist_c and p.vap_an else 0.0
        for lot in c_lots:
            lot[4] = c_preis
            lot[5] = 1.0
        for lot in etf_lots:
            lot[4] = preis
            lot[5] = 1.0

        b0 = b1 = etf_gain = g0 = g1 = ge = extra_gain = extra_interest = extra_gross = 0.0
        for month in range(12):
            m = year * 12 + month + 1
            # AVD: Rendite, Entnahme, steuerpflichtiger Anteil
            for pot in (pot0, pot1):
                pot[0] *= 1 + r_rente
                pot[1] *= 1 + r_rente
            w0 = min(rate0, pot0[0] + pot0[1])
            w1 = min(rate1, pot1[0] + pot1[1])
            f_m = faktor_unge(p.jahre + m / 12, p.rente + m / 12)
            b0 += avd_take(pot0, w0, f_m)
            b1 += avd_take(pot1, w1, f_m)
            g0 += w0
            g1 += w1
            # Privates ETF-Depot: FIFO-Verkauf
            preis *= 1 + r_rente
            etf_balance *= 1 + r_rente
            we = min(rate_etf, etf_balance)
            etf_gain += fifo_sale(etf_lots, preis, we)
            etf_balance = max(0.0, etf_balance - we)
            ge += we
            # Zusätzliches Kapital aus der Wiederanlage
            if szenario_key == "B":
                extra_interest += max(0.0, extra * r_extra)
            extra *= 1 + r_extra
            wx = min(rate_extra, extra)
            if ist_c and extra > 0:
                c_preis *= 1 + r_extra
                extra_gain += fifo_sale(c_lots, c_preis, wx)
                extra_basis = sum(l[1] + l[2] for l in c_lots)
            extra -= wx
            if ist_c:
                # Die FIFO-Tranchen sind die maßgebliche Bestandsgröße.
                extra = max(0.0, sum(l[0] * c_preis for l in c_lots))
                pruefe(abs(extra - sum(l[0] * c_preis for l in c_lots)) < .02 + 1e-8 * max(1, extra),
                       "C-Auszahlung: Tranchenabgleich")
            extra_gross += wx

            # Hypothetischer Netto-Restwert (ohne künftige Rendite), keine kumulierten Entnahmen.
            rem = n_monate - m
            brutto_auszahlung.append({"Alter": p.rente + m / 12,
                                      "AVD brutto": pot0[0] + pot0[1], "ETF brutto": etf_balance})
            f_rest = faktor_mittel(p.jahre, p.rente, m + 1, n_monate)
            net0 = pot_net(pot0, rem, zve, f_rest)
            net1 = pot_net(pot1, rem, zve, f_rest)
            if ist_c:
                net1 += max(0.0, extra - kapitalsteuer_basis(max(0.0, extra - extra_basis) * tf, zve, g))
            else:
                net1 += extra
            basis_left = sum(l[1] + l[2] for l in etf_lots)
            tax_left = kapitalsteuer_basis(max(0.0, max(0.0, etf_balance - basis_left) * tf - p.verfuegbar), zve, g)
            netto_auszahlung.append({"Alter": p.rente + m / 12,
                                     "AVD ohne Steuererstattungsanlage": net0,
                                     "AVD mit Steuererstattungsanlage": net1,
                                     "Privates ETF-Depot": max(0.0, etf_balance - tax_left)})

        # --- Jahressteuern ---
        tax0 = est(zve + b0) - est(zve)
        tax1 = est(zve + b1) - est(zve)
        # Realisierte Gewinne und VAP teilen sich den Jahres-Pauschbetrag.
        etf_basis_jahr = max(0.0, (etf_gain + vap_due) * tf - p.verfuegbar)
        tax_etf = kapitalsteuer_basis(etf_basis_jahr, zve, g)
        gp_ersparnis_etf += max(0.0, etf_basis_jahr * ABGELTUNG_INKL_SOLI - tax_etf)
        if szenario_key in ("B", "C"):
            # Die AVD-Auszahlung ist bereits Teil des tariflichen Einkommens.
            ertrag = (extra_gain + c_due) * tf if ist_c else extra_interest
            zusatz_basis = max(0.0, ertrag - p.verfuegbar)
            zusatz_tax = kapitalsteuer_basis(zusatz_basis, zve + b1, g)
            gp_ersparnis_zusatz += max(0.0, zusatz_basis * ABGELTUNG_INKL_SOLI - zusatz_tax)
            tax1 += zusatz_tax
        # VAP des laufenden Jahres nur auf die zum Jahresende gehaltenen Tranchen.
        if p.vap_an:
            accrue_vap(etf_lots, preis, p.basiszins)
            if ist_c:
                accrue_vap(c_lots, c_preis, p.basiszins)
        jahrestabelle.append({"Rentenjahr": year + 1, "Alter": p.rente + year + 1,
                              "AVD brutto": g0, "AVD ESt": tax0, "AVD netto": g0 - tax0,
                              "AVD mit Wiederanlage brutto": g1 + extra_gross,
                              "AVD mit Wiederanlage Steuer": tax1,
                              "ETF brutto": ge, "ETF Steuer": tax_etf, "ETF netto": ge - tax_etf})

    return SimpleNamespace(rate0=rate0, rate1=rate1, rate_extra=rate_extra, rate_etf=rate_etf,
                           brutto_auszahlung=brutto_auszahlung, netto_auszahlung=netto_auszahlung,
                           jahrestabelle=jahrestabelle, gp_ersparnis_etf=gp_ersparnis_etf,
                           gp_ersparnis_zusatz=gp_ersparnis_zusatz)


def berechne_modell(p: Eingaben):
    """Gesamte Modellrechnung. Rückgabe: alle Werte, die die Oberfläche anzeigt."""
    szenario_key = p.wiederanlage[0]
    tf, faktor = p.freistellungsfaktor, p.faktor_stichtag
    a = berechne_ansparphase(p)
    w = berechne_wiederanlage(p, a)
    z = berechne_auszahlungsphase(p, a, w, szenario_key)

    # --- Stichtagsvergleich am Ende der Ansparphase ---
    eigen = p.beitrag * 12 * p.jahre
    av_ertrag = a.av - eigen - a.zulagen
    etf_ertrag = a.etf - a.kostenbasis_etf
    av_steuer = avd_steuer(a.av_gefoerdert, a.av_ungefoerdert, a.av_ungefoerderte_einlagen,
                           p.auszahljahre, p.zve_rente, faktor)
    av_netto = a.av - av_steuer
    etf_bmg = max(0.0, etf_ertrag - a.vap_bereits_angesetzt) * tf
    av_netto_gesamt = w.verlauf_szenarien[-1][szenario_key]

    # Aufteilung der Steuerarten (nur Aufschlüsselung, keine zusätzlichen Abzüge).
    if szenario_key == "D":
        bmg_vergleich = avd_bmg(a.av_gefoerdert + w.konten["D_gefoerdert"],
                                a.av_ungefoerdert + w.konten["D_ungefoerdert"],
                                a.av_ungefoerderte_einlagen + w.einlagen["D_ungefoerdert"], faktor)
    else:
        bmg_vergleich = avd_bmg(a.av_gefoerdert, a.av_ungefoerdert, a.av_ungefoerderte_einlagen, faktor)
    steuer_ohne = est_pur(p.zve_rente)
    steuer_mit = est_pur(p.zve_rente + bmg_vergleich / p.auszahljahre)
    avd_est_anteil = max(0.0, steuer_mit - steuer_ohne) * p.auszahljahre
    avd_soli_anteil = max(0.0, soli_auf_est(steuer_mit) - soli_auf_est(steuer_ohne)) * p.auszahljahre
    if szenario_key == "B":
        zusaetzliche_teile = w.b_teile
    elif szenario_key == "C":
        zusaetzliche_teile = addiere(w.c_vap_teile, w.c_schluss_teile)
    else:
        zusaetzliche_teile = [0.0] * 4
    avd_teile = [avd_est_anteil + zusaetzliche_teile[0], avd_soli_anteil + zusaetzliche_teile[1],
                 zusaetzliche_teile[2], zusaetzliche_teile[3]]
    etf_teile_gesamt = addiere(a.etf_teile, a.etf_verkauf_teile)
    ist_c = szenario_key == "C"

    vergleich = [
        ("Eigene Einzahlungen", eigen, eigen),
        ("Staatliche Zulagen", a.zulagen, 0),
        ("Wertzuwachs aus Kapitalanlage", av_ertrag, etf_ertrag),
        ("Aus dem ETF bezahlte Vorabpauschalensteuer (kein Verkaufserlös)", 0, a.steuer_abgeflossen),
        ("Bruttovermögen", a.av, a.etf),
        ("AVD davon gefördertes Kapital", a.av_gefoerdert, 0),
        ("AVD davon ungefördertes Kapital", a.av_ungefoerdert, 0),
        ("AVD ungeförderte Eigenbeiträge (steuerliche Basis)", a.av_ungefoerderte_einlagen, 0),
        ("AVD ungeförderter Ertrag", max(0, a.av_ungefoerdert - a.av_ungefoerderte_einlagen), 0),
        ("Betrag für die Steuerberechnung (vereinfacht)",
         avd_bmg(a.av_gefoerdert, a.av_ungefoerdert, a.av_ungefoerderte_einlagen, faktor), etf_bmg),
        ("Bereits steuerlich berücksichtigte ETF-Erträge (Vorabpauschalen)",
         w.c_vap_alt if ist_c else 0, a.vap_bereits_angesetzt),
        ("Insgesamt berechnete Steuer auf Vorabpauschalen",
         sum(w.c_vap_teile) if ist_c else 0, a.steuer_vap_gesamt),
    ]
    if p.extern:
        vergleich.append(("Vorabpauschalensteuer aus externer Liquidität bezahlt", 0, a.steuer_vap_gesamt))
    vergleich += [
        ("Einkommensteuer (tariflich, inkl. Günstigerprüfung)", avd_teile[0], etf_teile_gesamt[0]),
        ("Solidaritätszuschlag auf Einkommensteuer", avd_teile[1], etf_teile_gesamt[1]),
        ("Kapitalertragsteuer (25 %, soweit angewendet)", avd_teile[2], etf_teile_gesamt[2]),
        ("Solidaritätszuschlag auf Kapitalertragsteuer", avd_teile[3], etf_teile_gesamt[3]),
        ("Steuerbelastung gesamt", sum(avd_teile), sum(etf_teile_gesamt)),
    ]
    if p.extern:
        vergleich.append(("Opportunitätskosten externer Steuerzahlungen", 0,
                          max(0.0, a.externe_steuer_fiktiv - a.steuer_vap_gesamt)))
    jt = z.jahrestabelle
    vergleich += [
        ("AVD-Nettovermögen ohne Steuererstattungsanlage", av_netto, a.etf_netto),
        ("Wiederanlage der Steuererstattung (netto)", av_netto_gesamt - av_netto, 0),
        ("Nettovermögen nach Steuern inklusive Wiederanlage", av_netto_gesamt, a.etf_netto),
        # Auszahlungsphase: kumulierte Werte, nicht mit Stichtagswerten gleichzusetzen.
        ("Steuern auf Auszahlungen bis Rentenende (inkl. Soli)",
         sum(r["AVD mit Wiederanlage Steuer"] for r in jt), sum(r["ETF Steuer"] for r in jt)),
        ("Summe Nettoauszahlungen bis Rentenende",
         sum(r["AVD mit Wiederanlage brutto"] - r["AVD mit Wiederanlage Steuer"] for r in jt),
         sum(r["ETF netto"] for r in jt)),
        ("Davon Steuerersparnis durch Günstigerprüfung",
         z.gp_ersparnis_zusatz if szenario_key in ("B", "C") else 0.0, z.gp_ersparnis_etf),
    ]

    return SimpleNamespace(
        p=p, a=a, w=w, z=z, szenario_key=szenario_key, vergleich=vergleich,
        av_netto_gesamt=av_netto_gesamt, etf_netto=a.etf_netto,
        av_jahr=a.av / p.auszahljahre, steuer_av_jahr=av_steuer / p.auszahljahre)


# =============================================================================
# 5. Streamlit-Oberfläche
# =============================================================================
def euro(v):
    return f"{v:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")


def geld(label, standard, key):
    """Betragseingabe im deutschen Format (z. B. 60.000,00)."""
    text = st.text_input(label, euro(standard).removesuffix(" €"), key=key).strip().replace("€", "").replace(" ", "")
    try:
        if not text or any(c not in "0123456789.," for c in text):
            raise ValueError
        value = float(text.replace(".", "").replace(",", "."))
        if not math.isfinite(value) or value < 0:
            raise ValueError
        return value
    except ValueError:
        st.error(f"Ungültiger Betrag für {label}. Beispiel: 60.000,00")
        st.stop()


def chart(df, cols, rentenlinie=None):
    data = df.reset_index().melt(id_vars="Alter", value_vars=cols, var_name="Anlage", value_name="Vermögen")
    data["Betrag"] = data["Vermögen"].map(euro)
    data["Lebensalter"] = data["Alter"].map(lambda a: f"{a:.1f}".replace(".", ",") + " Jahre")
    base = alt.Chart(data).encode(
        x=alt.X("Alter:Q", title="Lebensalter", scale=alt.Scale(zero=False)),
        y=alt.Y("Vermögen:Q", title="Vermögen (€)"),
        color=alt.Color("Anlage:N"))
    points = base.mark_circle(size=260, opacity=.001).encode(tooltip=[
        alt.Tooltip("Lebensalter:N", title="Alter"),
        alt.Tooltip("Anlage:N"), alt.Tooltip("Betrag:N", title="Vermögen")])
    grafik = base.mark_line(strokeWidth=1.5) + points
    if rentenlinie is not None:
        markierung = alt.Chart(pd.DataFrame({"Alter": [float(rentenlinie)]})).mark_rule(
            color="#808080", strokeDash=[5, 4], strokeWidth=1).encode(x="Alter:Q")
        grafik = grafik + markierung
    st.altair_chart(grafik.properties(height=360), width="stretch")


def tabelle(zeilen, ohne_euro=()):
    """Zeilen (Liste von Dicts) als Tabelle; Beträge im Euro-Format."""
    st.dataframe(pd.DataFrame([{k: (v if k in ohne_euro else euro(v)) for k, v in row.items()}
                               for row in zeilen]), hide_index=True, width="stretch")


def eingaben_sidebar():
    with st.sidebar:
        st.header("Einzahlungen und Anlage")
        beitrag = geld("Monatlicher Eigenbeitrag (€)", 150, "beitrag")
        rendite = st.number_input("Effektive Jahresrendite (%)", -99.0, 100.0, 6.0, step=.5)
        start = st.number_input("Alter bei AVD-Beginn", 18, 69, 24)
        frueher = st.toggle("Früherer Bezug einer gesetzlichen Altersrente/Pension (vor 65)", value=False,
            help="Nach § 1 Abs. 1 Satz 1 Nr. 2 AltZertG beginnt die Auszahlung frühestens mit 65 und spätestens mit 70. Früher nur, wenn vorher eine Leistung aus einem gesetzlichen Alterssicherungssystem beginnt.")
        rente_min = 62 if frueher else 65
        if start + 1 > 70:
            st.error("Der Auszahlungsbeginn muss spätestens mit 70 liegen. Bitte ein früheres Startalter wählen.")
            st.stop()
        rente = st.number_input("Rentenbeginn (Alter)", min_value=max(rente_min, start + 1), max_value=70,
                                value=min(70, max(67, start + 1, rente_min)))
        ende = st.number_input("Auszahlung bis Alter", min_value=max(85, rente + 1), max_value=110,
                               value=max(85, rente + 1))
        rendite_rente = st.number_input("Jahresrendite während der Auszahlungsphase (%)", -50.0, 30.0, 6.0,
                                        step=.5, key="rendite_rente", help="Unabhängig von der Ansparrendite einstellbar.")

        st.header("Einkommen und Steuer")
        st.caption("Einkommensteuertarif: geltender § 32a EStG, Tarifstand 2026. Für zukünftige Modelljahre konstant unterstellt.")
        zve_anspar = geld("Jährliches zVE in der Ansparphase (€)", 60000, "zve_anspar")
        zve_rente = geld("Jährliches zVE im Ruhestand ohne AVD (€)", 30000, "zve_rente")
        st.caption("zVE ist nicht das Bruttogehalt. Beide Werte bleiben im Modell konstant.")

        st.header("Besteuerung privates ETF-Depot")
        guenstiger_an = st.toggle("Günstigerprüfung nach § 32d Abs. 6 EStG berücksichtigen", value=True,
            help="Vergleicht jährlich die Abgeltungsteuer inklusive Soli mit der zusätzlichen tariflichen Einkommensteuer inklusive Soli. Kirchensteuer wird nicht modelliert.")
        teilfreistellung_prozent = st.select_slider(
            "Teilfreistellung für das private ETF-Depot", options=[0, 15, 30], value=30,
            format_func=lambda x: f"{x} %",
            help="30 %: Aktienfonds mit dauerhaft mehr als 50 % Aktienbeteiligungen laut Anlagebedingungen, z. B. ein qualifizierter MSCI-World-ETF. 15 %: Mischfonds mit mindestens 25 % Aktienbeteiligungen, z. B. ein entsprechender Aktien-Anleihen-Fonds. 0 %: Fonds ohne diese Voraussetzungen, z. B. ein reiner Anleihenfonds. Maßgeblich sind die Fondsregeln, nicht deine persönliche Wahl (§§ 2, 20 InvStG).")
        st.caption({0: "Keine Teilfreistellung", 15: "Mischfonds-Szenario", 30: "Aktienfonds-Szenario"}[teilfreistellung_prozent])

        st.subheader("Sparer-Pauschbetrag und Vorabpauschale")
        pauschbetrag_an = st.toggle("Sparer-Pauschbetrag berücksichtigen", value=True)
        pauschbetrag = geld("Jährlicher Sparer-Pauschbetrag (€)", 1000, "pauschbetrag") if pauschbetrag_an else 0.0
        anderweitig = geld("Davon anderweitig ausgeschöpft (€)", 0, "anderweitig") if pauschbetrag_an else 0.0
        if anderweitig > pauschbetrag:
            st.error("Der anderweitig ausgeschöpfte Betrag darf den Sparer-Pauschbetrag nicht übersteigen.")
            st.stop()
        vap_an = st.toggle("Vorabpauschale berücksichtigen", value=True)
        finanzierung = st.radio("Finanzierung der Vorabpauschalensteuer", [ETF_VERKAUF, EXTERNE_LIQUIDITAET],
            horizontal=False, help="Beim ETF-Verkauf wird der Steuerbetrag aus dem Depot entnommen. Der Verkauf kann selbst steuerpflichtige Gewinne auslösen. Bei externer Liquidität wird die Steuer außerhalb des Depots bezahlt.")
        basiszins = st.number_input("Angenommener jährlicher Basiszins (%)", min_value=0.0, max_value=20.0,
            value=3.20, step=0.1, disabled=not vap_an,
            help="3,20 % ist der zuletzt veröffentlichte Basiszins (BMF-Schreiben vom 13.01.2026, maßgeblich für die Vorabpauschale 2026). Für künftige Jahre ist der Basiszins unbekannt und wird hier konstant angenommen.") / 100
        st.caption("Vereinfachtes Modell für einen thesaurierenden ETF. Der Pauschbetrag wird jährlich neu berücksichtigt.")

        st.header("Wiederanlage der Steuererstattung")
        wiederanlage = st.selectbox("Szenario für die Ergebnisanzeige", SZENARIEN, index=2)
        tageszins = st.number_input("Tagesgeldrendite jährlich (%)", min_value=0.0, max_value=20.0, value=2.0, step=0.25) / 100
        st.caption("Die vier Szenarien werden immer gemeinsam berechnet. Steuererstattungen werden jeweils erst im Folgejahr angelegt.")

        st.header("Kinder")
        kinder = []
        for i in range(st.number_input("Anzahl Kinder", 0, 20, 0)):
            with st.expander(f"Kind {i + 1}"):
                alter = st.number_input("Alter bei Depotbeginn (negativ = künftige Geburt)", -70, 60, 0, key=f"kind_{i}")
                bis = st.number_input("Kindergeldanspruch bis Alter (Annahme)", 1, 25, 18, key=f"bis_{i}")
                kinder.append((alter, bis))

    if beitrag > VERTRAGSGRENZE_MONAT:
        st.error("Der Jahresbeitrag überschreitet 6.840 €. Bitte höchstens 570 € monatlich eingeben.")
        st.stop()
    return Eingaben(beitrag=beitrag, rendite=rendite, start=start, rente=rente, ende=ende,
                    rendite_rente=rendite_rente, zve_anspar=zve_anspar, zve_rente=zve_rente,
                    guenstiger_an=guenstiger_an, teilfreistellung_prozent=teilfreistellung_prozent,
                    verfuegbar=pauschbetrag - anderweitig, vap_an=vap_an, finanzierung=finanzierung,
                    basiszins=basiszins, wiederanlage=wiederanlage, tageszins=tageszins, kinder=kinder)


def oberflaeche():
    st.set_page_config(page_title="AVD-Steuermodell", layout="wide")
    st.title("Altersvorsorgedepot vs. ETF-Depot")
    st.caption("Illustratives Steuermodell: ESt-Tarif nach geltendem § 32a EStG (Tarifstand 2026) | Einzelveranlagung, thesaurierender ETF, konstante Parameter | inklusive Soli, ohne Kirchensteuer. Kein zertifizierter Auszahlungsplan.")
    p = eingaben_sidebar()
    try:
        e = berechne_modell(p)
    except ModellFehler as fehler:
        st.error(f"Interne Plausibilitätsprüfung fehlgeschlagen: {fehler}. Bitte die Eingaben prüfen.")
        st.stop()
    a, w, z, key = e.a, e.w, e.z, e.szenario_key

    # --- Kopfzeile ---
    st.info(f"Ansparphase **{p.jahre} Jahre** | Auszahlungsphase **{p.auszahljahre} Jahre** | Eigenbeitrag **{euro(p.beitrag)} monatlich**")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Grenzsteuersatz Ansparphase", f"{grenz(p.zve_anspar) * 100:.1f} %")
    k2.metric("Grenzsteuersatz Ruhestand", f"{grenz(p.zve_rente) * 100:.1f} %")
    k3.metric("Zulagen insgesamt", euro(a.zulagen))
    k4.metric("Zusätzliche Steuerersparnis (ohne Erträge aus Wiederanlage)", euro(a.extra_steuer))

    # --- Vergleichstabelle ---
    st.subheader("Vergleich am Ende der Ansparphase")
    st.caption("Auf einen Blick: Wie viel wurde eingezahlt, wie hoch ist das Depotvermögen und was bleibt rechnerisch nach Steuern? Die Steuerwerte sind Schätzungen für einen Vergleich zum Rentenbeginn.")
    st.caption(f"AVD-Gesamtergebnis einschließlich Steuererstattungen: {p.wiederanlage}")
    st.caption(f"ETF-Teilfreistellung: {p.teilfreistellung_prozent} % (Modellszenario)")
    wichtig = ("Eigene Einzahlungen", "Staatliche Zulagen", "Wertzuwachs aus Kapitalanlage", "Bruttovermögen",
               "Nettovermögen nach Steuern inklusive Wiederanlage", "Summe Nettoauszahlungen bis Rentenende")
    st.markdown("**Wichtigste Ergebnisse**")
    st.dataframe(pd.DataFrame([{"Position": n, "Altersvorsorgedepot": euro(x), "Privates ETF-Depot": euro(y)}
                               for n, x, y in e.vergleich if n in wichtig]),
                 hide_index=True, width="stretch", height=265)
    st.markdown("**Vollständige Vergleichstabelle**")
    st.dataframe(pd.DataFrame([{"Position": n, "Altersvorsorgedepot": euro(x), "Privates ETF-Depot": euro(y)}
                               for n, x, y in e.vergleich]),
                 hide_index=True, width="stretch", height=36 * len(e.vergleich) + 40)
    st.caption("Die Stichtagswerte am Ende der Ansparphase sind nicht mit den gesamten Nettoauszahlungen gleichzusetzen. Die letzten drei Zeilen berücksichtigen die simulierte Auszahlungsphase, die Rendite im Ruhestand und die Günstigerprüfung.")
    if p.extern:
        st.caption("Bei externer Steuerzahlung wird zusätzlich der hypothetische entgangene Anlageertrag bis zum Rentenbeginn berücksichtigt. Die Zeile zur Steuer zeigt nur den nominal gezahlten Betrag; der Nettovergleich enthält den aufgezinst entgangenen Betrag.")
    st.caption("Die Steuerarten-Zeilen sind eine Aufschlüsselung der Modellsteuer, keine zusätzlichen Abzüge. Bei Szenario C sind Vorabpauschale und zugehörige Steuer in der AVD-Spalte enthalten. Die spätere Veräußerung ist eine rechnerische Annahme.")
    st.caption("ETF-Wertzuwachs = aktuelles Depotvermögen abzüglich der noch enthaltenen Anschaffungskosten; Verkäufe zur Steuerfinanzierung sind gesondert ausgewiesen. "
               "Die ETF-Bemessungsgrundlage berücksichtigt die bis zum Verkaufszeitpunkt bereits angesetzten "
               "Vorabpauschalen und die Teilfreistellung; der Sparer-Pauschbetrag wird erst bei der Steuerberechnung abgezogen.")
    st.metric("Rechnerischer Vermögensvorteil des AVD nach Steuern", euro(e.av_netto_gesamt - e.etf_netto))
    st.caption(f"Vergleichstabelle: vereinfachte Nachsteuerbewertung am Ansparende (ohne Rendite in der Rente). Jährliche AVD-Bruttoauszahlung {euro(e.av_jahr)}, geschätzte ESt {euro(e.steuer_av_jahr)}. Die tatsächliche Auszahlungsrechnung folgt unten.")

    # --- Diagramme ---
    st.subheader("Vermögensentwicklung vor Steuern: Anspar- und Auszahlungsphase")
    werte = [{"Alter": float(p.start), "AVD brutto": 0., "ETF brutto": 0.}]
    werte += [{"Alter": v["Alter"], "AVD brutto": v["AVD brutto"], "ETF brutto": v["ETF brutto"]} for v in a.verlauf]
    werte += z.brutto_auszahlung
    chart(pd.DataFrame(werte).set_index("Alter"), ["AVD brutto", "ETF brutto"], rentenlinie=p.rente)
    st.caption(f"Die Kurven zeigen den Depotbestand vor Steuern. Ab der senkrechten Linie beginnt die monatliche Auszahlung; angenommen werden {p.rendite_rente:.1f} % Rendite pro Jahr im Ruhestand.")

    st.subheader("Geschätztes Vermögen nach Steuern: Anspar- und Auszahlungsphase")
    netto = [{"Alter": float(p.start), "AVD ohne Steuererstattungsanlage": 0.0,
              "AVD mit Steuererstattungsanlage": 0.0, "Privates ETF-Depot": 0.0}]
    netto += [{"Alter": float(s["Alter"]), "AVD ohne Steuererstattungsanlage": s["AVD ohne"],
               "AVD mit Steuererstattungsanlage": s[key], "Privates ETF-Depot": s["ETF"]}
              for s in w.verlauf_szenarien]
    netto += z.netto_auszahlung
    chart(pd.DataFrame(netto).set_index("Alter"),
          ["AVD ohne Steuererstattungsanlage", "AVD mit Steuererstattungsanlage", "Privates ETF-Depot"],
          rentenlinie=p.rente)
    st.caption("Ab Rentenbeginn: monatlich fortgeschriebener Bestand abzüglich geschätzter Steuer "
               "auf den verbleibenden Bestand. Die tatsächlich auf Entnahmen entfallende Jahressteuer "
               "wird in der folgenden Tabelle ausgewiesen; Netto-Restwert ist keine kumulierte Auszahlung.")

    # --- Auszahlungsphase ---
    st.subheader("Auszahlungsphase: Was wird monatlich ausgezahlt?")
    st.caption("Der Schalter für die Günstigerprüfung wirkt auf die Kapitalerträge während der Auszahlung. Die Vergleichstabelle am Ende der Ansparphase zeigt dagegen eine separate rechnerische Stichtagsbewertung.")
    st.caption("Brutto ist der Betrag vor Steuerabzug, netto der tatsächlich verfügbare Betrag. Die Steuern werden für jedes Rentenjahr berechnet.")
    m1, m2, m3 = st.columns(3)
    m1.metric("AVD brutto / Monat", euro(z.rate0))
    m2.metric("AVD mit Wiederanlage brutto / Monat", euro(z.rate1 + z.rate_extra))
    m3.metric("ETF brutto / Monat", euro(z.rate_etf))
    st.metric("Steuerersparnis durch Günstigerprüfung im ETF während der Auszahlungsphase",
              euro(z.gp_ersparnis_etf) if p.guenstiger_an else euro(0))
    if key in ("B", "C"):
        st.caption(f"Zusätzliche Steuerersparnis in Szenario {key} während der Auszahlung: {euro(z.gp_ersparnis_zusatz) if p.guenstiger_an else euro(0)}.")
    jt = z.jahrestabelle
    summe_avd_netto = sum(r["AVD netto"] for r in jt)
    summe_avd_mit_netto = sum(r["AVD mit Wiederanlage brutto"] - r["AVD mit Wiederanlage Steuer"] for r in jt)
    summe_etf_netto = sum(r["ETF netto"] for r in jt)
    st.markdown("**Durchschnitt pro Monat über die gesamte Auszahlungsphase**")
    if jt:
        n = len(jt) * 12
        d1, d2, d3 = st.columns(3)
        d1.metric("AVD netto / Monat", euro(summe_avd_netto / n))
        d2.metric("AVD mit Wiederanlage netto / Monat", euro(summe_avd_mit_netto / n))
        d3.metric("ETF netto / Monat", euro(summe_etf_netto / n))
    st.markdown("**Jahresübersicht: Auszahlungen und Steuern**")
    tabelle(jt, ohne_euro=("Rentenjahr", "Alter"))
    st.caption(f"Summe Nettoauszahlungen bis Alter {p.ende}: AVD {euro(summe_avd_netto)} | "
               f"AVD mit Wiederanlage {euro(summe_avd_mit_netto)} | ETF {euro(summe_etf_netto)}. "
               "Diese Summen berücksichtigen die Rendite in der Auszahlungsphase und sind nicht "
               "mit der vereinfachten Nachsteuer-Bewertung am Ansparende gleichzusetzen.")
    st.caption("Bruttoentnahmen sind je Depot konstant, Nettoauszahlungen variieren mit der Jahressteuer. "
               "ETF-Verkäufe verwenden FIFO-Anschaffungstranchen; die Vorabpauschale wird jahresweise berechnet. "
               "Bei externer Finanzierung der VAP in der Ansparphase ist deren bereits bezahlte Steuer "
               "nicht erneut vom Depot abgezogen.")

    # --- ETF-Steuern Ansparphase ---
    st.subheader("ETF-Steuern während der Ansparphase")
    st.caption("Die Vorabpauschale ist ein jährlich steuerlich angesetzter ETF-Ertrag, nicht die gezahlte Steuer. Bereits berücksichtigte Beträge werden beim späteren Verkauf angerechnet.")
    st.caption("Die Vorabpauschale eines Jahres gilt erst Anfang des Folgejahres als zugeflossen. "
               "Bei einem Verkauf zum Jahresende wird die Vorabpauschale dieses Jahres deshalb nicht zusätzlich angesetzt. "
               "Bereits angesetzte Vorabpauschalen mindern den Veräußerungsgewinn.")
    tabelle(a.vap_jahresdaten, ohne_euro=("Ansparjahr", "Alter"))

    # --- Förderung ---
    st.subheader("Staatliche Förderung und zusätzliche Steuererstattung pro Jahr")
    st.caption("Zulagen fließen direkt ins Altersvorsorgedepot. Die zusätzliche Steuererstattung ergibt sich nur, wenn der Sonderausgabenabzug günstiger ist als die Zulagen allein.")
    st.caption("§ 10a Abs. 1 Satz 6 EStG ab 2027: Der einmalige Berufseinsteigerbonus von 200 € wird dem AVD gutgeschrieben, aber bei Sonderausgabenabzug und Günstigerprüfung nicht als maßgebliche Zulage berücksichtigt. Günstigerprüfung nach § 10a Abs. 2 EStG auf Ebene der tariflichen Einkommensteuer; bei gewährtem Abzug wird die Zulage der Einkommensteuer hinzugerechnet (§ 2 Abs. 6 Satz 2 EStG) und der Solidaritätszuschlag auf diese Einkommensteuer berechnet.")
    tabelle([{"Alter": v["Alter"], "Grundzulage": v["Grundzulage"], "Kinderzulage": v["Kinderzulage"],
              "Berufseinsteigerbonus": v["Berufseinsteigerbonus"],
              "Sonderausgabenabzug (§ 10a)": v["Sonderausgabenabzug"],
              "Steuerersparnis vor Anrechnung": v["Steuerersparnis vor Anrechnung"],
              "Abzüglich maßgeblicher Zulagen (ohne Berufseinsteigerbonus)": -v["Angerechnete Zulagen"],
              "Zusätzliche Steuererstattung": v["Zusätzlicher Steuerbonus"],
              "Gesamtförderung": v["Gesamtförderung"]} for v in a.verlauf], ohne_euro=("Alter",))
    st.caption("AVD-Zwei-Topf-Modell: Geförderte Leistungen zu 100 % tariflich steuerpflichtig; "
               "ungeförderte Einlagen steuerfrei und 50 % des positiven Ertrags tariflich steuerpflichtig "
               "(nur bei mindestens 12 Vertragsjahren und Auszahlung nach dem 62. Geburtstag; sonst 100 %, § 20 Abs. 1 Nr. 6 Satz 2 EStG). "
               "Die Auszahlungsphase wird monatlich als Auszahlungsplan simuliert; eine lebenslange Leibrente ist beim AVD nicht vorgesehen. "
               "Die Nachsteuerwerte am Ansparende bleiben eine separate vereinfachte Bewertung.")
    st.warning("Modellgrenzen: Gesetzlicher Einkommensteuertarif 2026 als konstanter Modell-Tarifstand, keine Prognose künftiger Tarife. "
               "Einzelveranlagung, kein Splittingtarif, keine Kirchensteuer. Das zvE wird als gegeben unterstellt und bleibt konstant; "
               "Kinderfreibeträge sind darin ggf. enthalten und werden für die Soli-Bemessung nicht gesondert angesetzt. "
               "Vorabpauschale mit konstantem angenommenem Basiszins, jährlicher Sparer-Pauschbetrag, keine Produktkosten. "
               "ETF-Verkäufe (Steuerfinanzierung und Auszahlung) nach FIFO-Anschaffungstranchen; einstellbare Rendite im Ruhestand. "
               "Die zusätzliche Steuererstattung aus § 10a wird in den Szenarien A–D angelegt. Keine Teilkapitalauszahlung.")

    # --- Szenarien A–D ---
    st.subheader("Was passiert mit den Steuererstattungen? Vier Varianten")
    if w.d_hinweis_extern:
        st.info(f"Szenario D: {euro(w.konten['D_extern'])} Steuererstattungen passten nicht mehr in die Vertragsgrenze von 6.840 € und werden unverzinst außerhalb des AVD gehalten (Modellannahme).")
    st.caption("A: Steuererstattungen unverzinst behalten | B: auf Tagesgeld anlegen | C: in einen zusätzlichen ETF investieren | "
               "D: im Altersvorsorgedepot wiederanlegen, zunächst freies Förderbudget bis 1.800 € Eigenbeiträge jährlich, Rest ungefördert. "
               "Steuererstattungen werden erst im Folgejahr investiert.")
    letzte = w.verlauf_szenarien[-1]
    labels = {"A": "A · Unverzinst", "B": "B · Tagesgeld", "C": "C · Privater ETF", "D": "D · AVD-Wiederanlage"}
    st.dataframe(pd.DataFrame([{"Szenario": labels[k], "Nettovermögen gesamt": euro(letzte[k]),
                                "Differenz zum privaten ETF": euro(letzte[k] - letzte["ETF"])} for k in "ABCD"]),
                 hide_index=True, width="stretch", height=185)
    st.caption(f"Szenario D: zusätzliche geförderte Eigenbeiträge {euro(w.einlagen['D_gefoerdert'])}, "
               f"ungeförderte Eigenbeiträge {euro(w.einlagen['D_ungefoerdert'])}, "
               f"zusätzliche Zulagen {euro(w.d_zulagen)}.")
    st.caption(f"Ausgewähltes Szenario im Nachsteuerdiagramm: {p.wiederanlage}. Die Tabelle zeigt weiterhin alle vier Varianten.")
    st.warning("Wissenschaftliche Modellgrenzen der Wiederanlage: Künftige Steuertarife, Zulagenansprüche und Vertragsbedingungen sind Modellannahmen. "
               "B und C verwenden den Pauschbetrag jeweils innerhalb ihrer eigenen AVD-Alternative; "
               "C berücksichtigt die Vorabpauschale des zweiten ETF je Tranche. "
               "Bei D wird die Förderlücke anhand der regulären Jahresbeiträge berechnet; Erstattungen und zusätzliche Förderwirkungen "
               "werden mit einem Jahr Verzug modelliert. Die Besteuerung ungeförderter AVD-Erträge folgt § 22 Nr. 5 Satz 2 Buchst. c EStG "
               "in der Modellauslegung (Unterschiedsbetrag, ggf. hälftig). "
               "Die Szenarien sind Sensitivitätsrechnungen, keine steuerrechtlich verbindlichen Endergebnisse.")


# Streamlit startet die Datei als __main__; beim Import (z. B. für Tests) wird nur gerechnet.
if __name__ == "__main__":
    oberflaeche()
