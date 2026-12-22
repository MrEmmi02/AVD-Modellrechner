import math
import pandas as pd
import altair as alt
import streamlit as st

st.set_page_config(page_title="AVD-Steuermodell", layout="wide")
st.title("Altersvorsorgedepot vs. ETF-Depot")
st.caption("Illustratives Steuermodell | Tarif nach Regierungsentwurf ESt-Reform 2027 | inklusive Solidaritätszuschlag, ohne Kirchensteuer")

def euro(v):
    return f"{v:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")

def est_pur(zve):
    x = math.floor(max(0, zve))
    if x <= 12564: t = 0
    elif x <= 17799:
        y = (x - 12564) / 10000
        t = (952.24*y + 1400)*y
    elif x <= 70600:
        z = (x - 17799) / 10000
        t = (170.74*z + 2397)*z + 993.86
    elif x <= 249999: t = .42*x - 11241.73
    elif x <= 279999: t = .45*x - 18741.70
    else: t = .47*x - 24341.68
    return max(0, math.floor(t))

def soli_auf_est(einkommensteuer):
    # Einzelveranlagung, Freigrenze und Milderungszone nach SolzG.
    e=max(0.0,einkommensteuer)
    if e<=20350: return 0.0
    return min(0.055*e,0.119*(e-20350))

def est(zve):
    e=est_pur(zve)
    return e+soli_auf_est(e)

# Die Kapitalertragsteuer wird nur innerhalb einer Vergleichsalternative optimiert.
guenstiger_an=True
kapital_zve=0.0

def kapitalsteuer_basis(basis, zve=None):
    b=max(0.0,basis)
    abgeltung=b*0.25*1.055
    if not guenstiger_an or b==0: return abgeltung
    grund=kapital_zve if zve is None else zve
    tarif=max(0.0,est(grund+b)-est(grund))
    return min(abgeltung,tarif)

def steuer_aufteilung(basis, zve):
    """Zerlegt die berechnete Kapitalertragsteuer in ESt/Soli oder KESt/Soli."""
    b=max(0.0,basis)
    flat=b*.25*1.055
    pure=max(0.0,est_pur(zve+b)-est_pur(zve))
    sol=max(0.0,soli_auf_est(est_pur(zve+b))-soli_auf_est(est_pur(zve)))
    if guenstiger_an and pure+sol < flat-1e-8:
        return (pure,sol,0.0,0.0)
    return (0.0,0.0,b*.25,b*.25*.055)

def avd_bmg(gefoerdert, ungefoerdert, ungefoerderte_einlagen):
    """§ 22 Nr. 5 Satz 1 und Satz 2 Buchst. c EStG, Modell: 50 % des
    positiven ungeförderten Unterschiedsbetrags bei erfüllter 12/62-Regel.
    Keine Ertragsanteilsbesteuerung einer lebenslangen Leibrente.
    """
    gewinn = max(0.0, ungefoerdert - ungefoerderte_einlagen)
    return max(0.0, gefoerdert) + 0.5 * gewinn

def avd_steuer(gefoerdert, ungefoerdert, ungefoerderte_einlagen, jahre, zve):
    """Jahresgleiche Entnahme ohne Rendite nach Rentenbeginn; tarifliche Mehrsteuer."""
    bmg = avd_bmg(gefoerdert, ungefoerdert, ungefoerderte_einlagen)
    return (est(zve + bmg / jahre) - est(zve)) * jahre

def grenz(zve):
    return (est_pur(zve+100)-est_pur(zve))/100

def geld(label, standard, key):
    text = st.text_input(label, euro(standard).removesuffix(" €"), key=key).strip().replace("€", "").replace(" ", "")
    try:
        if not text or any(c not in "0123456789.," for c in text): raise ValueError
        value = float(text.replace(".", "").replace(",", "."))
        if not math.isfinite(value) or value < 0: raise ValueError
        return value
    except ValueError:
        st.error(f"Ungültiger Betrag für {label}. Beispiel: 60.000,00")
        st.stop()

def steuer_aufteilung_delta(neu_basis, alte_basis, zve):
    a=steuer_aufteilung(neu_basis,zve)
    b=steuer_aufteilung(alte_basis,zve)
    return tuple(x-y for x,y in zip(a,b))

def etf_steuerrechnung(gewinn, freistellungsfaktor, freibetrag, vorher_basis=0.0):
    steuerpflichtig = max(0.0, gewinn) * freistellungsfaktor
    verbleibend = max(0.0, steuerpflichtig - freibetrag)
    return kapitalsteuer_basis(vorher_basis+verbleibend)-kapitalsteuer_basis(vorher_basis), min(freibetrag, steuerpflichtig)


def kapitalsteuer(ertrag, frei, faktor=1.0):
    basis=max(0.0,ertrag*faktor)
    return kapitalsteuer_basis(max(0.0,basis-max(0.0,frei)))

def annuity(capital, n, r):
    if capital <= 0 or n <= 0: return 0.0
    if abs(r) < 1e-12: return capital/n
    return capital*r/(1-(1+r)**(-n))

def fifo_sale(lots, price, amount):
    """FIFO-Anteilverkauf; steuerliche Basis inkl. bereits angesetzter VAP."""
    units = amount/price if price > 0 else 0.0
    profit = 0.0
    while units > 1e-9 and lots:
        lot = lots[0]
        take = min(units,lot[0]); ratio = take/lot[0]
        profit += take*price - ratio*(lot[1]+lot[2])
        lot[0] -= take; lot[1] *= 1-ratio; lot[2] *= 1-ratio
        lot[3] *= 1-ratio
        units -= take
        if lot[0] < 1e-9: lots.pop(0)
    return profit

def realize_pending_vap(lots):
    """VAP pro Kauftranche einmalig zum Jahresbeginn ansetzen."""
    due = sum(lot[3] for lot in lots)
    for lot in lots:
        lot[2] += lot[3]
        lot[3] = 0.0
    return due

def accrue_vap(lots, end_price, base_rate):
    """VAP am Jahresende je noch gehaltener Tranche; Wertzuwachsgrenze.
    Ref-Preis und Zeitgewicht werden zu Beginn des Jahres bzw. beim Kauf gesetzt.
    """
    total = 0.0
    for lot in lots:
        units, _, _, _, reference_price, weight = lot
        base = units*reference_price*base_rate*0.7*weight
        appreciation = max(0.0,units*(end_price-reference_price))
        amount = min(max(0.0,base),appreciation)
        lot[3] += amount
        total += amount
    return total

def avd_take(pot, amount):
    total = pot[0]+pot[1]
    if total <= 0: return 0.0
    amount = min(total,max(0.0,amount))
    funded = amount*pot[0]/total
    unfunded = amount-funded
    basis_used = pot[2]*unfunded/pot[1] if pot[1]>0 else 0.0
    pot[0] = max(0.0,pot[0]-funded)
    pot[1] = max(0.0,pot[1]-unfunded)
    pot[2] = max(0.0,pot[2]-basis_used)
    return funded+0.5*max(0.0,unfunded-basis_used)

def pot_net(pot, months, zve):
    if months <= 0: return 0.0
    return max(0.0,pot[0]+pot[1]-avd_steuer(*pot,months/12,zve))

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

with st.sidebar:
    st.header("Einzahlungen und Anlage")
    beitrag = geld("Monatlicher Eigenbeitrag (€)", 150, "beitrag")
    rendite = st.number_input("Effektive Jahresrendite (%)", -99.0, 100.0, 6.0, step=.5)
    start = st.number_input("Alter bei AVD-Beginn", 18, 69, 24)
    rente = st.number_input("Rentenbeginn (Alter)", min_value=max(65,start+1), max_value=70, value=max(67,start+1))
    ende = st.number_input("Auszahlung bis Alter", min_value=max(85,rente+1), max_value=110, value=max(85,rente+1))
    rendite_rente = st.number_input("Jahresrendite während der Auszahlungsphase (%)", -50.0, 30.0, float(rendite), step=.5)
    st.header("Einkommen und Steuer")
    zve_anspar = geld("Jährliches zVE in der Ansparphase (€)", 60000, "zve_anspar")
    zve_rente = geld("Jährliches zVE im Ruhestand ohne AVD (€)", 30000, "zve_rente")
    st.caption("zVE ist nicht das Bruttogehalt. Beide Werte bleiben im Modell konstant.")
    st.header("Besteuerung privates ETF-Depot")
    guenstiger_an = st.toggle("Günstigerprüfung nach § 32d Abs. 6 EStG berücksichtigen",value=True,help="Vergleicht jährlich die Abgeltungsteuer inklusive Soli mit der zusätzlichen tariflichen Einkommensteuer inklusive Soli. Kirchensteuer wird nicht modelliert.")
    teilfreistellung_prozent = st.select_slider(
        "Teilfreistellung für das private ETF-Depot",
        options=[0, 15, 30], value=30,
        format_func=lambda x: f"{x} %",
        help="30 %: Aktienfonds mit dauerhaft mehr als 50 % Aktienbeteiligungen laut Anlagebedingungen, z. B. ein qualifizierter MSCI-World-ETF. 15 %: Mischfonds mit mindestens 25 % Aktienbeteiligungen, z. B. ein entsprechender Aktien-Anleihen-Fonds. 0 %: Fonds ohne diese Voraussetzungen, z. B. ein reiner Anleihenfonds. Maßgeblich sind die Fondsregeln, nicht deine persönliche Wahl (§§ 2, 20 InvStG).")
    st.caption({0:"Keine Teilfreistellung",15:"Mischfonds-Szenario",30:"Aktienfonds-Szenario"}[teilfreistellung_prozent])
    st.subheader("Sparer-Pauschbetrag und Vorabpauschale")
    pauschbetrag_an = st.toggle("Sparer-Pauschbetrag berücksichtigen", value=True)
    pauschbetrag = geld("Jährlicher Sparer-Pauschbetrag (€)", 1000, "pauschbetrag") if pauschbetrag_an else 0.0
    anderweitig = geld("Davon anderweitig ausgeschöpft (€)", 0, "anderweitig") if pauschbetrag_an else 0.0
    if anderweitig > pauschbetrag:
        st.error("Der anderweitig ausgeschöpfte Betrag darf den Sparer-Pauschbetrag nicht übersteigen.")
        st.stop()
    verfuegbar = pauschbetrag - anderweitig
    vap_an = st.toggle("Vorabpauschale berücksichtigen", value=True)
    finanzierung = st.radio("Finanzierung der Vorabpauschalensteuer", ["ETF-Anteile verkaufen", "Externe Liquidität"], horizontal=False, help="Beim ETF-Verkauf wird der Steuerbetrag aus dem Depot entnommen. Der Verkauf kann selbst steuerpflichtige Gewinne auslösen. Bei externer Liquidität wird die Steuer außerhalb des Depots bezahlt.")
    basiszins = st.number_input("Angenommener jährlicher Basiszins (%)", min_value=0.0,
        max_value=20.0, value=2.53, step=0.1, disabled=not vap_an,
        help="2,53 % ist der veröffentlichte Basiszins für 2025. Für künftige Jahre ist der Basiszins unbekannt und wird hier konstant angenommen.") / 100
    st.caption("Vereinfachtes Modell für einen thesaurierenden ETF. Der Pauschbetrag wird jährlich neu berücksichtigt.")
    st.header("Wiederanlage der Steuererstattung")
    wiederanlage = st.selectbox("Szenario für die Ergebnisanzeige", [
        "A – Ansammeln ohne Verzinsung", "B – Tagesgeld", "C – Privater ETF", "D – Wiederanlage im AVD"], index=2)
    tageszins = st.number_input("Tagesgeldrendite jährlich (%)", min_value=0.0, max_value=20.0, value=2.0, step=0.25) / 100
    st.caption("Die vier Szenarien werden immer gemeinsam berechnet. Steuererstattungen werden jeweils erst im Folgejahr angelegt.")
    st.header("Kinder")
    kinder=[]
    for i in range(st.number_input("Anzahl Kinder", 0, 20, 0)):
        with st.expander(f"Kind {i+1}"):
            alter = st.number_input("Alter bei Depotbeginn (negativ = künftige Geburt)", -70, 60, 0, key=f"kind_{i}")
            bis = st.number_input("Kindergeldanspruch bis Alter (Annahme)", 1, 25, 18, key=f"bis_{i}")
            kinder.append((alter,bis))

if beitrag > 570:
    st.warning("Bei mehr als 570 € monatlich ist die AVD-Rechnung hypothetisch und liegt außerhalb der regulären Vertragsgrenze von 6.840 € jährlich. Die Zulagen bleiben begrenzt.")

freistellungsfaktor = 1 - teilfreistellung_prozent / 100
jahre, auszahljahre = rente-start, ende-rente
kapital_zve = zve_anspar
r = (1+rendite/100)**(1/12)-1
av=etf=zulagen=extra_steuer=0.0
av_gefoerdert=av_ungefoerdert=av_ungefoerderte_einlagen=0.0
verlauf=[]
vap_vorjahr = 0.0
vap_bereits_angesetzt = 0.0
vap_gesamt = 0.0
steuer_vap_gesamt = 0.0
verkaufssteuer_finanzierung = 0.0
steuer_abgeflossen = 0.0
kostenbasis_etf = 0.0
steuer_vap_aktuell = 0.0
steuer_verkauf = 0.0
etf_teile = [0.0]*4
vap_jahresdaten = []
# Steuerliche ETF-Tranche:
# [Anteile, Anschaffungskosten, bereits angesetzte VAP, noch nicht zugeflossene VAP,
#  Referenzkurs fuer das Beitragsjahr, zeitanteiliges Basiszins-Gewicht].
etf_lots = []
etf_preis = 1.0
for j in range(jahre):
    # Vorjahres-VAP nur der tatsächlich noch gehaltenen Kauftranchen zuführen.
    vap_zufluss = realize_pending_vap(etf_lots)
    steuer_vap_aktuell, verbrauch = etf_steuerrechnung(vap_zufluss,freistellungsfaktor,verfuegbar)
    steuer_vap_gesamt += steuer_vap_aktuell
    basis_vap=max(0.0,vap_zufluss*freistellungsfaktor-verfuegbar)
    basis_jahr=basis_vap
    etf_teile=[a+b for a,b in zip(etf_teile,steuer_aufteilung(basis_vap,zve_anspar))]
    rest_freibetrag = max(0.0,verfuegbar-verbrauch)
    steuer_durch_verkauf = 0.0
    if finanzierung == "ETF-Anteile verkaufen" and steuer_vap_aktuell > 0 and etf > 0:
        # FIFO auch für die Verkäufe zur Finanzierung der VAP-Steuer.
        # Bruttoverkauf iterativ inkl. Steuer auf den Finanzierungsverkauf.
        brutto = min(etf,steuer_vap_aktuell)
        for _ in range(50):
            preview = [lot.copy() for lot in etf_lots]
            gewinn = fifo_sale(preview,etf_preis,brutto)
            steuer_durch_verkauf, _ = etf_steuerrechnung(gewinn,freistellungsfaktor,rest_freibetrag,basis_jahr)
            neu = min(etf,steuer_vap_aktuell+steuer_durch_verkauf)
            if abs(neu-brutto)<0.000001:
                brutto = neu
                break
            brutto = neu
        gewinn = fifo_sale(etf_lots,etf_preis,brutto)
        steuer_durch_verkauf,verbrauch_verkauf = etf_steuerrechnung(gewinn,freistellungsfaktor,rest_freibetrag,basis_jahr)
        rest_freibetrag = max(0.0,rest_freibetrag-verbrauch_verkauf)
        etf = max(0.0,etf-brutto)
        verkaufssteuer_finanzierung += steuer_durch_verkauf
        basis_verkauf=max(0.0,gewinn*freistellungsfaktor-rest_freibetrag-verbrauch_verkauf)
        # rest_freibetrag wurde bereits vermindert: ursprünglichen Rest rekonstruieren.
        basis_verkauf=max(0.0,gewinn*freistellungsfaktor-(rest_freibetrag+verbrauch_verkauf))
        etf_teile=[a+b for a,b in zip(etf_teile,steuer_aufteilung_delta(basis_jahr+basis_verkauf,basis_jahr,zve_anspar))]
        basis_jahr += basis_verkauf
        steuer_abgeflossen += steuer_vap_aktuell+steuer_durch_verkauf
    # Nur die nach dem Jahresanfangsverkauf noch gehaltenen Anteile zählen.
    for lot in etf_lots:
        lot[4] = etf_preis
        lot[5] = 1.0
    kostenbasis_etf = sum(lot[1] for lot in etf_lots)
    vap_bereits_angesetzt = sum(lot[2] for lot in etf_lots)
    startwert_etf = etf
    j_gefoerderte_einlagen = 0.0
    for monat in range(1,13):
        # Identische Monatsrendite, getrennte steuerliche Herkunft der Beiträge.
        # Jahresfördergrenze 1.800 EUR: monatliche Zuordnung bis zur Grenze.
        monat_gefoerdert = min(beitrag, max(0.0, 1800.0 - j_gefoerderte_einlagen))
        monat_ungefoerdert = beitrag - monat_gefoerdert
        j_gefoerderte_einlagen += monat_gefoerdert
        av_gefoerdert = av_gefoerdert*(1+r) + monat_gefoerdert
        av_ungefoerdert = av_ungefoerdert*(1+r) + monat_ungefoerdert
        av_ungefoerderte_einlagen += monat_ungefoerdert
        av = av_gefoerdert + av_ungefoerdert
        etf_preis *= 1+r
        etf=etf*(1+r)+beitrag
        if beitrag > 0:
            etf_lots.append([beitrag/etf_preis,beitrag,0.0,0.0,etf_preis,(13-monat)/12])
    aktiv=sum(1 for alter,bis in kinder if alter+j<bis and alter+j+1>0)
    basis=min(beitrag*12,1800)
    grund=(.5*min(basis,360)+.25*min(max(basis-360,0),1440)) if basis>=120 else 0
    kind=aktiv*min(basis,300) if basis>=120 else 0
    bonus=200 if j==0 and start<25 and basis>=120 else 0
    z=grund+kind+bonus
    av_gefoerdert += z
    av = av_gefoerdert + av_ungefoerdert
    zulagen+=z
    # § 10a Abs. 1 Satz 6 EStG ab 2027: Der einmalige Bonus nach
    # § 84 Satz 2 erhöht weder die Abzugsbasis noch den für die
    # Günstigerprüfung maßgeblichen Zulageanspruch.
    zulage_guenstiger = grund + kind
    sonderausgaben = basis + zulage_guenstiger
    steuerersparnis_vor_anrechnung = est(zve_anspar)-est(max(0,zve_anspar-sonderausgaben))
    steuerbonus=max(0,steuerersparnis_vor_anrechnung-zulage_guenstiger)
    extra_steuer+=steuerbonus
    einzahlung_jahr=beitrag*12
    kostenbasis_etf += einzahlung_jahr
    # Jahres-VAP wird je gehaltener Tranche berechnet, mit anteiliger
    # Besitzzeit bei unterjährigen Käufen und Wertzuwachsgrenze je Tranche.
    vap_aktuell = accrue_vap(etf_lots,etf_preis,basiszins) if vap_an else 0.0
    vap_gesamt += vap_aktuell
    kostenbasis_etf = sum(lot[1] for lot in etf_lots)
    vap_bereits_angesetzt = sum(lot[2] for lot in etf_lots)
    # Fiktive vollständige Veräußerung zum Jahresende vor Zufluss der VAP dieses Jahres.
    gewinn_etf=max(0.0,etf-kostenbasis_etf-vap_bereits_angesetzt)
    steuer_verkauf,_=etf_steuerrechnung(gewinn_etf,freistellungsfaktor,rest_freibetrag,basis_jahr)
    etf_verkauf_teile=steuer_aufteilung_delta(basis_jahr+max(0.0,gewinn_etf*freistellungsfaktor-rest_freibetrag),basis_jahr,zve_anspar)
    etf_netto=etf-(steuer_vap_gesamt if finanzierung == "Externe Liquidität" else 0)-steuer_verkauf
    verlauf.append({"Alter":start+j+1,"AVD brutto":av,"ETF brutto":etf,"ETF netto":etf_netto,
                    "AVD gefördert":av_gefoerdert,"AVD ungefördert":av_ungefoerdert,
                  "AVD ungeförderte Einlagen":av_ungefoerderte_einlagen,
                  "Grundzulage":grund,"Kinderzulage":kind,"Berufseinsteigerbonus":bonus,
                    "Steuerersparnis vor Anrechnung":steuerersparnis_vor_anrechnung,
                    "Angerechnete Zulagen":zulage_guenstiger,
                  "Sonderausgabenabzug":sonderausgaben,
                  "Zusätzlicher Steuerbonus":steuerbonus,
                    "Gesamtförderung":z+steuerbonus})
    vap_jahresdaten.append({"Ansparjahr":j+1,"Alter":start+j+1,
                            "Vorabpauschale des Jahres":vap_aktuell,
                            "Steuer auf VAP des Vorjahres":steuer_vap_aktuell,
                            "Steuer auf Finanzierungsverkauf":steuer_durch_verkauf,
                            "Genutzter Pauschbetrag":verbrauch,
                            "ETF netto bei Verkauf":etf_netto})
    vap_vorjahr=vap_aktuell

eigen=beitrag*12*jahre
av_ertrag=av-eigen-zulagen
etf_ertrag=etf-kostenbasis_etf
av_jahr=av/auszahljahre
av_steuer=avd_steuer(av_gefoerdert,av_ungefoerdert,av_ungefoerderte_einlagen,auszahljahre,zve_rente)
steuer_av_jahr=av_steuer/auszahljahre
etf_steuer=steuer_vap_gesamt+verkaufssteuer_finanzierung+steuer_verkauf
av_netto=av-av_steuer
etf_netto=etf-steuer_verkauf-(steuer_vap_gesamt if finanzierung == "Externe Liquidität" else 0)
etf_bmg=max(0.0,etf_ertrag-vap_bereits_angesetzt)*freistellungsfaktor
# Vier Szenarien der Wiederanlage. Die Erstattung aus Jahr j wird erst in Jahr j+1 investiert.
# Die D-Rechnung trennt zusätzliche geförderte und ungeförderte Beiträge.
def grundzulage(jahresbeitrag):
    b = min(jahresbeitrag, 1800.0)
    return (.5 * min(b, 360) + .25 * min(max(b - 360, 0), 1440)) if b >= 120 else 0.0

def zusatznetto(kapital, jahre_auszahlung):
    if kapital <= 0: return 0.0
    steuer = (est(zve_rente + kapital / jahre_auszahlung) - est(zve_rente)) * jahre_auszahlung
    return kapital - steuer

konten = {"A":0.0,"B":0.0,"C":0.0,"D_gefoerdert":0.0,"D_ungefoerdert":0.0}
einlagen = {"A":0.0,"B":0.0,"C":0.0,"D_gefoerdert":0.0,"D_ungefoerdert":0.0}
c_vap_alt = 0.0
c_vap_pending = 0.0
c_vap_teile = [0.0]*4
b_teile = [0.0]*4
d_zulagen = 0.0
d_nachsteuer = 0.0
d_steuerbonus_naechstes_jahr = 0.0
verlauf_szenarien = []
for j, v in enumerate(verlauf):
    # Rendite auf das am Jahresanfang vorhandene Kapital.
    b_vorher = konten["B"]
    c_vorher = konten["C"]
    konten["B"] *= 1 + tageszins
    konten["C"] *= 1 + rendite / 100
    konten["D_gefoerdert"] *= 1 + rendite / 100
    konten["D_ungefoerdert"] *= 1 + rendite / 100
    # Nur die B-Alternative nutzt ihren Pauschbetrag; nicht mit ETF-Vergleich vermischen.
    b_basis=max(0.0,b_vorher*tageszins-verfuegbar)
    b_teile=[a+b for a,b in zip(b_teile,steuer_aufteilung(b_basis,zve_anspar))]
    konten["B"] -= kapitalsteuer(b_vorher*tageszins,verfuegbar)
    # VAP des Zusatz-ETF: vereinfachte Jahresbetrachtung; Zufluss im Folgejahr.
    c_vap_alt += c_vap_pending
    c_basis=max(0.0,c_vap_pending*freistellungsfaktor-verfuegbar)
    c_vap_teile=[a+b for a,b in zip(c_vap_teile,steuer_aufteilung(c_basis,zve_anspar))]
    c_vap_tax = kapitalsteuer(c_vap_pending,verfuegbar,freistellungsfaktor)
    if c_vap_tax and konten["C"]:
        anteil=min(1.0,c_vap_tax/konten["C"])
        einlagen["C"] *= 1-anteil
        c_vap_alt *= 1-anteil
        konten["C"] *= 1-anteil
    c_vap_pending = (min(max(0.0,c_vorher*rendite/100),c_vorher*basiszins*.7) if vap_an else 0.0)
    if j > 0:
        erstattung = verlauf[j-1]["Zusätzlicher Steuerbonus"]
        for k in ("A", "B", "C"):
            konten[k] += erstattung
            einlagen[k] += erstattung
        d_einzahlung = erstattung + d_steuerbonus_naechstes_jahr
        # Nur noch nicht durch reguläre Eigenbeiträge genutztes Förderbudget.
        regulär = min(1800.0, beitrag * 12)
        gef = min(d_einzahlung, max(0.0, 1800.0 - regulär))
        unge = d_einzahlung - gef
        # Zusätzliche Grundzulage aus der höheren geförderten Einzahlung.
        zusatz_zulage = max(0.0, grundzulage(regulär + gef) - grundzulage(regulär))
        # Zusätzliche Günstigerprüfung, ohne Doppelzählung der Zulage.
        alte_bmg = regulär + v["Grundzulage"] + v["Kinderzulage"]
        neu_bmg = alte_bmg + gef + zusatz_zulage
        steuer_diff = est(max(0, zve_anspar - alte_bmg)) - est(max(0, zve_anspar - neu_bmg))
        d_steuerbonus_naechstes_jahr = max(0.0, steuer_diff - zusatz_zulage)
        konten["D_gefoerdert"] += gef + zusatz_zulage
        konten["D_ungefoerdert"] += unge
        einlagen["D_gefoerdert"] += gef
        einlagen["D_ungefoerdert"] += unge
        d_zulagen += zusatz_zulage
    # B: Zinssteuer ist bereits jährlich vom Tagesgeldkonto abgegangen.
    # C: Fiktive Schlussveräusserung nach Abzug bereits angesetzter VAP.
    c_gewinn = max(0.0,konten["C"]-einlagen["C"]-c_vap_alt)
    c_vap_basis=max(0.0,c_vap_pending*freistellungsfaktor-verfuegbar)
    c_sale_basis=max(0.0,c_gewinn*freistellungsfaktor-max(0.0,verfuegbar-c_vap_pending*freistellungsfaktor))
    c_steuer=kapitalsteuer_basis(c_vap_basis+c_sale_basis)-kapitalsteuer_basis(c_vap_basis)
    # D: geförderte zusätzliche Auszahlung voll tarifpflichtig; ungeförderte
    # Einlagen steuerfrei, positiver Gewinn bei 12/62-Annahme hälftig tarifpflichtig.
    # Gemeinsame progressive Besteuerung der zusätzlichen AVD-Auszahlungen
    # mit dem bereits vorhandenen AVD, statt getrennte Grundfreibeträge anzusetzen.
    basis_bmg = avd_bmg(v["AVD gefördert"],v["AVD ungefördert"],v["AVD ungeförderte Einlagen"])
    zusammen_bmg = avd_bmg(v["AVD gefördert"]+konten["D_gefoerdert"],
                            v["AVD ungefördert"]+konten["D_ungefoerdert"],
                            v["AVD ungeförderte Einlagen"]+einlagen["D_ungefoerdert"])
    d_mehrsteuer = (est(zve_rente+zusammen_bmg/auszahljahre)
                    - est(zve_rente+basis_bmg/auszahljahre))*auszahljahre
    d_netto = konten["D_gefoerdert"] + konten["D_ungefoerdert"] - d_mehrsteuer
    basis_netto = v["AVD brutto"] - avd_steuer(v["AVD gefördert"],v["AVD ungefördert"],
                          v["AVD ungeförderte Einlagen"],auszahljahre,zve_rente)
    verlauf_szenarien.append({"Alter":v["Alter"], "A":basis_netto+konten["A"],
        "B":basis_netto+konten["B"], "C":basis_netto+konten["C"]-c_steuer,
        "D":basis_netto+d_netto, "ETF":v["ETF netto"]})

szenario_key = wiederanlage[0]
av_netto_gesamt = verlauf_szenarien[-1][szenario_key]
zusatz_netto = av_netto_gesamt - av_netto
st.info(f"Ansparphase **{jahre} Jahre** | Auszahlungsphase **{auszahljahre} Jahre** | Eigenbeitrag **{euro(beitrag)} monatlich**")
a,b,c,d=st.columns(4)
a.metric("Grenzsteuersatz Ansparphase",f"{grenz(zve_anspar)*100:.1f} %")
b.metric("Grenzsteuersatz Ruhestand",f"{grenz(zve_rente)*100:.1f} %")
c.metric("Zulagen insgesamt",euro(zulagen))
d.metric("Zusätzliche Steuerersparnis (nicht reinvestiert)",euro(extra_steuer))

# Aufteilung der Steuerarten in der Vergleichstabelle. Keine erneuten Steuerabzüge.
if szenario_key=="D":
    bmg_vergleich=avd_bmg(av_gefoerdert+konten["D_gefoerdert"],
        av_ungefoerdert+konten["D_ungefoerdert"],av_ungefoerderte_einlagen+einlagen["D_ungefoerdert"])
else:
    bmg_vergleich=avd_bmg(av_gefoerdert,av_ungefoerdert,av_ungefoerderte_einlagen)
steuer_ohne=est_pur(zve_rente)
steuer_mit=est_pur(zve_rente+bmg_vergleich/auszahljahre)
avd_est_anteil=max(0.0,steuer_mit-steuer_ohne)*auszahljahre
avd_soli_anteil=max(0.0,soli_auf_est(steuer_mit)-soli_auf_est(steuer_ohne))*auszahljahre
if szenario_key=="B":
    zusaetzliche_teile=b_teile
elif szenario_key=="C":
    c_schluss=steuer_aufteilung_delta(c_vap_basis+c_sale_basis,c_vap_basis,zve_anspar)
    zusaetzliche_teile=[a+b for a,b in zip(c_vap_teile,c_schluss)]
else:
    zusaetzliche_teile=[0.0]*4
avd_teile=[avd_est_anteil+zusaetzliche_teile[0],avd_soli_anteil+zusaetzliche_teile[1],
           zusaetzliche_teile[2],zusaetzliche_teile[3]]
etf_teile_gesamt=[a+b for a,b in zip(etf_teile,etf_verkauf_teile)]

st.subheader("Vergleich am Ende der Ansparphase")
st.caption("Auf einen Blick: Wie viel wurde eingezahlt, wie hoch ist das Depotvermögen und was bleibt rechnerisch nach Steuern? Die Steuerwerte sind Schätzungen für einen Vergleich zum Rentenbeginn.")
st.caption(f"AVD-Gesamtergebnis einschließlich Steuererstattungen: {wiederanlage}")
st.caption(f"ETF-Teilfreistellung: {teilfreistellung_prozent} % (Modellszenario)")
vergleich = [
    ("Eigene Einzahlungen",eigen,eigen),
    ("Staatliche Zulagen",zulagen,0),
    ("Wertzuwachs aus Kapitalanlage",av_ertrag,etf_ertrag),
    ("Aus dem ETF bezahlte Vorabpauschalensteuer (kein Verkaufserlös)",0,steuer_abgeflossen),
    ("Bruttovermögen",av,etf),
    ("AVD davon gefördertes Kapital",av_gefoerdert,0),
    ("AVD davon ungefördertes Kapital",av_ungefoerdert,0),
    ("AVD ungeförderte Eigenbeiträge (steuerliche Basis)",av_ungefoerderte_einlagen,0),
    ("AVD ungeförderter Ertrag",max(0,av_ungefoerdert-av_ungefoerderte_einlagen),0),
    ("Betrag für die Steuerberechnung (vereinfacht)",avd_bmg(av_gefoerdert,av_ungefoerdert,av_ungefoerderte_einlagen),etf_bmg),
    ("Bereits steuerlich berücksichtigte ETF-Erträge (Vorabpauschalen)",c_vap_alt if szenario_key=="C" else 0,vap_bereits_angesetzt),
    ("Insgesamt berechnete Steuer auf Vorabpauschalen",sum(c_vap_teile) if szenario_key=="C" else 0,steuer_vap_gesamt),
    *([("Vorabpauschalensteuer aus externer Liquidität bezahlt",0,steuer_vap_gesamt)]
      if finanzierung == "Externe Liquidität" else []),
    ("Einkommensteuer (tariflich, inkl. Günstigerprüfung)",avd_teile[0],etf_teile_gesamt[0]),
    ("Solidaritätszuschlag auf Einkommensteuer",avd_teile[1],etf_teile_gesamt[1]),
    ("Kapitalertragsteuer (25 %, soweit angewendet)",avd_teile[2],etf_teile_gesamt[2]),
    ("Solidaritätszuschlag auf Kapitalertragsteuer",avd_teile[3],etf_teile_gesamt[3]),
    ("Steuerbelastung gesamt",sum(avd_teile),sum(etf_teile_gesamt)),
    ("AVD-Nettovermögen ohne Steuererstattungsanlage",av_netto,etf_netto),
    ("Wiederanlage der Steuererstattung (netto)",zusatz_netto,0),
    ("Nettovermögen nach Steuern inklusive Wiederanlage",av_netto_gesamt,etf_netto),
]
# Die beiden Tabellen werden nach der Auszahlungsrechnung gefüllt, damit der
# Schalter zur Günstigerprüfung auch in der oberen Tabelle sichtbar wird.
platzhalter_vergleich = st.empty()
if finanzierung == "Externe Liquidität":
    st.caption("Die Position 'Vorabpauschalensteuer aus externer Liquidität bezahlt' zeigt den bereits in der gesamten Steuerbelastung enthaltenen Abfluss außerhalb des ETF-Depots. Sie wird nicht nochmals abgezogen.")
st.caption("Die Steuerarten-Zeilen sind eine Aufschlüsselung der Modellsteuer, keine zusätzlichen Abzüge. Bei Szenario C sind Vorabpauschale und zugehörige Steuer in der AVD-Spalte enthalten. Die spätere Veräußerung ist eine rechnerische Annahme. ")
st.caption("ETF-Wertzuwachs = aktuelles Depotvermögen abzüglich der noch enthaltenen Anschaffungskosten; Verkäufe zur Steuerfinanzierung sind gesondert ausgewiesen. "
           "Die ETF-Bemessungsgrundlage berücksichtigt die bis zum Verkaufszeitpunkt bereits angesetzten "
           "Vorabpauschalen und die Teilfreistellung; der Sparer-Pauschbetrag wird erst bei der Steuerberechnung abgezogen. "
           "Das ist kein steuerrechtlicher Ertragsanteil einer Leibrente.")
st.metric("Rechnerischer Vermögensvorteil des AVD nach Steuern",euro(av_netto_gesamt-etf_netto))
st.caption(f"Vergleichstabelle: vereinfachte Nachsteuerbewertung am Ansparende (ohne Rendite in der Rente). Jährliche AVD-Bruttoauszahlung {euro(av_jahr)}, geschätzte ESt {euro(steuer_av_jahr)}. Die tatsächliche Auszahlungsrechnung folgt unten.")

# Monatlicher Auszahlungsplan: feste Bruttoentnahme je Depot; Steuern mindern
# die verfügbare Auszahlung, nicht nochmals den bereits entnommenen Depotbestand.
n_monate = auszahljahre*12
r_rente = (1+rendite_rente/100)**(1/12)-1
pot0 = [av_gefoerdert,av_ungefoerdert,av_ungefoerderte_einlagen]
pot1 = pot0.copy()
if szenario_key == "D":
    pot1[0] += konten["D_gefoerdert"]
    pot1[1] += konten["D_ungefoerdert"]
    pot1[2] += einlagen["D_ungefoerdert"]
extra = konten[szenario_key] if szenario_key != "D" else 0.0
extra_basis = einlagen["C"] + c_vap_alt if szenario_key == "C" else 0.0
rate0 = annuity(av,n_monate,r_rente)
rate1 = annuity(pot1[0]+pot1[1],n_monate,r_rente)
rate_etf = annuity(etf,n_monate,r_rente)
r_extra = (1+tageszins)**(1/12)-1 if szenario_key == "B" else (0.0 if szenario_key == "A" else r_rente)
rate_extra = annuity(extra,n_monate,r_extra)
price = etf_preis
etf_balance = etf
# Noch nicht zugeflossene VAP ist pro Tranche gespeichert.
brutto_auszahlung = []
netto_auszahlung = []
jahrestabelle = []
gp_ersparnis_etf = 0.0
gp_ersparnis_zusatz = 0.0
for year in range(auszahljahre):
    kapital_zve = zve_rente
    # VAP des Vorjahres gilt Anfang des neuen Jahres als zugeflossen.
    vap_due = realize_pending_vap(etf_lots)
    for lot in etf_lots:
        lot[4] = price
        lot[5] = 1.0
    etf_open = etf_balance
    b0=b1=etf_gain=g0=g1=ge=extra_gain=extra_interest=extra_gross=0.0
    for month in range(12):
        m=year*12+month+1
        for pot in (pot0,pot1):
            pot[0] *= 1+r_rente
            pot[1] *= 1+r_rente
        w0=min(rate0,pot0[0]+pot0[1])
        w1=min(rate1,pot1[0]+pot1[1])
        b0 += avd_take(pot0,w0)
        b1 += avd_take(pot1,w1)
        g0 += w0; g1 += w1
        price *= 1+r_rente
        etf_balance *= 1+r_rente
        we=min(rate_etf,etf_balance)
        etf_gain += fifo_sale(etf_lots,price,we)
        etf_balance=max(0.0,etf_balance-we)
        ge += we
        if szenario_key != "D":
            interest = extra*r_extra
            extra_interest += max(0.0,interest) if szenario_key == "B" else 0.0
            extra *= 1+r_extra
            wx=min(rate_extra,extra)
            if szenario_key == "C" and extra>0:
                cost=extra_basis*wx/extra
                extra_gain += max(0.0,wx-cost)
                extra_basis-=cost
            extra-=wx
            extra_gross += wx
        rem=n_monate-m
        brutto_auszahlung.append({"Alter":rente+m/12,
            "AVD brutto":pot0[0]+pot0[1],"ETF brutto":etf_balance})
        # Hypothetischer Netto-Restwert ohne künftige Rendite, nicht kumulierte Entnahmen.
        net0=pot_net(pot0,rem,zve_rente)
        net1=pot_net(pot1,rem,zve_rente)
        if szenario_key == "C":
            net1 += max(0.0,extra-kapitalsteuer_basis(max(0.0,extra-extra_basis)*freistellungsfaktor,zve_rente))
        else: net1 += extra
        basis_left=sum(l[1]+l[2] for l in etf_lots)
        tax_left=kapitalsteuer_basis(max(0.0,max(0.0,etf_balance-basis_left)*freistellungsfaktor-verfuegbar),zve_rente)
        netto_auszahlung.append({"Alter":rente+m/12,
            "AVD ohne Steuererstattungsanlage":net0,
            "AVD mit Steuererstattungsanlage":net1,
            "Privates ETF-Depot":max(0.0,etf_balance-tax_left)})
    tax0=est(zve_rente+b0)-est(zve_rente)
    tax1=est(zve_rente+b1)-est(zve_rente)
    # Realisierte Gewinne und VAP teilen sich den Jahres-Pauschbetrag.
    etf_basis_jahr=max(0.0,(etf_gain+vap_due)*freistellungsfaktor-verfuegbar)
    tax_etf=kapitalsteuer_basis(etf_basis_jahr,zve_rente)
    gp_ersparnis_etf += max(0.0,etf_basis_jahr*.26375-tax_etf)
    if szenario_key in ("B","C"):
        # Die AVD-Auszahlung ist bereits Teil des tarifpflichtigen Einkommens.
        zusatz_basis=max(0.0,(extra_gain*freistellungsfaktor if szenario_key=="C" else extra_interest)-verfuegbar)
        zusatz_tax=kapitalsteuer_basis(zusatz_basis,zve_rente+b1)
        gp_ersparnis_zusatz += max(0.0,zusatz_basis*.26375-zusatz_tax)
        tax1 += zusatz_tax
    # VAP des laufenden Jahres nur auf zum Jahresende gehaltene Tranchen.
    # Keine VAP auf bereits während des Jahres vollständig verkaufte Tranchen.
    if vap_an:
        accrue_vap(etf_lots,price,basiszins)
    jahrestabelle.append({"Rentenjahr":year+1,"Alter":rente+year+1,
        "AVD brutto":g0,"AVD ESt":tax0,"AVD netto":g0-tax0,
        "AVD mit Wiederanlage brutto":g1+extra_gross,
        "AVD mit Wiederanlage Steuer":tax1,
        "ETF brutto":ge,"ETF Steuer":tax_etf,"ETF netto":ge-tax_etf})

# Zusätzliche Auszahlungszeilen in der bestehenden oberen Vergleichstabelle.
# Stichtagsvermögen und kumulierte Nettoauszahlungen werden ausdrücklich getrennt.
summe_etf_steuer = sum(row["ETF Steuer"] for row in jahrestabelle)
summe_etf_netto = sum(row["ETF netto"] for row in jahrestabelle)
summe_avd_steuer = sum(row["AVD mit Wiederanlage Steuer"] for row in jahrestabelle)
summe_avd_netto = sum(row["AVD mit Wiederanlage brutto"]-row["AVD mit Wiederanlage Steuer"] for row in jahrestabelle)
vergleich += [
    ("Steuern auf Auszahlungen bis Rentenende (inkl. Soli)",summe_avd_steuer,summe_etf_steuer),
    ("Summe Nettoauszahlungen bis Rentenende",summe_avd_netto,summe_etf_netto),
    ("Davon Steuerersparnis durch Günstigerprüfung",gp_ersparnis_zusatz if szenario_key in ("B","C") else 0.0,gp_ersparnis_etf),
]
with platzhalter_vergleich.container():
    st.markdown("**Wichtigste Ergebnisse**")
    st.dataframe(pd.DataFrame([{"Position":name,"Altersvorsorgedepot":euro(a),"Privates ETF-Depot":euro(b)}
        for name,a,b in vergleich if name in ("Eigene Einzahlungen","Staatliche Zulagen","Wertzuwachs aus Kapitalanlage","Bruttovermögen","Nettovermögen nach Steuern inklusive Wiederanlage","Summe Nettoauszahlungen bis Rentenende")]),
        hide_index=True,width="stretch",height=265)
    st.markdown("**Vollständige Vergleichstabelle**")
    st.dataframe(pd.DataFrame([{"Position":name,"Altersvorsorgedepot":euro(a),"Privates ETF-Depot":euro(b)}
        for name,a,b in vergleich]),hide_index=True,width="stretch",height=36*len(vergleich)+40)
    st.caption("Die Stichtagswerte am Ende der Ansparphase sind nicht mit den gesamten Nettoauszahlungen gleichzusetzen. Die letzten drei Zeilen berücksichtigen die simulierte Auszahlungsphase, die Rendite im Ruhestand und die Günstigerprüfung.")

st.subheader("Vermögensentwicklung vor Steuern: Anspar- und Auszahlungsphase")
werte=[{"Alter":float(start),"AVD brutto":0.,"ETF brutto":0.}]
werte += [{"Alter":v["Alter"],"AVD brutto":v["AVD brutto"],"ETF brutto":v["ETF brutto"]} for v in verlauf]
werte += brutto_auszahlung
chart(pd.DataFrame(werte).set_index("Alter"),["AVD brutto","ETF brutto"],rentenlinie=rente)
st.caption(f"Die Kurven zeigen den Depotbestand vor Steuern. Ab der senkrechten Linie beginnt die monatliche Auszahlung; angenommen werden {rendite_rente:.1f} % Rendite pro Jahr im Ruhestand.")

st.subheader("Geschätztes Vermögen nach Steuern: Anspar- und Auszahlungsphase")
netto=[{"Alter":float(start),"AVD ohne Steuererstattungsanlage":0.0,
        "AVD mit Steuererstattungsanlage":0.0,"Privates ETF-Depot":0.0}]
for v, szen in zip(verlauf, verlauf_szenarien):
    steuer=avd_steuer(v["AVD gefördert"],v["AVD ungefördert"],
                      v["AVD ungeförderte Einlagen"],auszahljahre,zve_rente)
    netto.append({"Alter":float(v["Alter"]),
        "AVD ohne Steuererstattungsanlage":v["AVD brutto"]-steuer,
        "AVD mit Steuererstattungsanlage":szen[szenario_key],
        "Privates ETF-Depot":v["ETF netto"]})
netto += netto_auszahlung
chart(pd.DataFrame(netto).set_index("Alter"),
      ["AVD ohne Steuererstattungsanlage","AVD mit Steuererstattungsanlage",
       "Privates ETF-Depot"],rentenlinie=rente)
st.caption("Ab Rentenbeginn: monatlich fortgeschriebener Bestand abzüglich geschätzter Steuer "
           "auf den verbleibenden Bestand. Die tatsächlich auf Entnahmen entfallende Jahressteuer "
           "wird in der folgenden Tabelle ausgewiesen; Netto-Restwert ist keine kumulierte Auszahlung.")

st.subheader("Auszahlungsphase: Was wird monatlich ausgezahlt?")
st.caption("Der Schalter für die Günstigerprüfung wirkt auf die Kapitalerträge während der Auszahlung. Die Vergleichstabelle am Ende der Ansparphase zeigt dagegen eine separate rechnerische Stichtagsbewertung.")
st.caption("Brutto ist der Betrag vor Steuerabzug, netto der tatsächlich verfügbare Betrag. Die Steuern werden für jedes Rentenjahr berechnet.")
a,b,c=st.columns(3)
a.metric("AVD brutto / Monat",euro(rate0))
b.metric("AVD mit Wiederanlage brutto / Monat",euro(rate1+rate_extra))
c.metric("ETF brutto / Monat",euro(rate_etf))
st.metric("Steuerersparnis durch Günstigerprüfung im ETF während der Auszahlungsphase",
          euro(gp_ersparnis_etf) if guenstiger_an else euro(0))
if szenario_key in ("B","C"):
    st.caption(f"Zusätzliche Steuerersparnis in Szenario {szenario_key} während der Auszahlung: {euro(gp_ersparnis_zusatz) if guenstiger_an else euro(0)}.")
st.markdown("**Durchschnitt pro Monat über die gesamte Auszahlungsphase**")
if jahrestabelle:
    n = len(jahrestabelle)*12
    x,y,z=st.columns(3)
    x.metric("AVD netto / Monat",euro(sum(r["AVD netto"] for r in jahrestabelle)/n))
    y.metric("AVD mit Wiederanlage netto / Monat",euro(sum(r["AVD mit Wiederanlage brutto"]-r["AVD mit Wiederanlage Steuer"] for r in jahrestabelle)/n))
    z.metric("ETF netto / Monat",euro(sum(r["ETF netto"] for r in jahrestabelle)/n))
st.markdown("**Jahresübersicht: Auszahlungen und Steuern**")
st.dataframe(pd.DataFrame([{k:(euro(v) if k not in ("Rentenjahr","Alter") else v)
    for k,v in row.items()} for row in jahrestabelle]),hide_index=True,width="stretch")
summe_avd_netto = sum(row["AVD netto"] for row in jahrestabelle)
summe_etf_netto = sum(row["ETF netto"] for row in jahrestabelle)
summe_avd_mit_netto = sum(row["AVD mit Wiederanlage brutto"]-row["AVD mit Wiederanlage Steuer"] for row in jahrestabelle)
st.caption(f"Summe Nettoauszahlungen bis Alter {ende}: AVD {euro(summe_avd_netto)} | "
           f"AVD mit Wiederanlage {euro(summe_avd_mit_netto)} | ETF {euro(summe_etf_netto)}. "
           "Diese Summen berücksichtigen die Rendite in der Auszahlungsphase und sind nicht "
           "mit der vereinfachten Nachsteuer-Bewertung am Ansparende gleichzusetzen.")
st.caption("Bruttoentnahmen sind je Depot konstant, Nettoauszahlungen variieren mit der Jahressteuer. "
           "ETF-Verkäufe verwenden FIFO-Anschaffungstranchen; VAP bleibt jahresweise vereinfacht. "
           "Bei externer Finanzierung der VAP in der Ansparphase ist deren bereits bezahlte Steuer "
           "nicht erneut vom Depot abgezogen.")

st.subheader("ETF-Steuern während der Ansparphase")
st.caption("Die Vorabpauschale ist ein jährlich steuerlich angesetzter ETF-Ertrag, nicht die gezahlte Steuer. Bereits berücksichtigte Beträge werden beim späteren Verkauf angerechnet.")
st.caption("Die Vorabpauschale eines Jahres gilt erst Anfang des Folgejahres als zugeflossen. "
           "Bei einem Verkauf zum Jahresende wird die Vorabpauschale dieses Jahres deshalb nicht zusätzlich angesetzt. "
           "Bereits angesetzte Vorabpauschalen mindern den Veräußerungsgewinn.")
st.dataframe(pd.DataFrame([{k:(euro(v) if k not in ("Ansparjahr","Alter") else v)
                            for k,v in row.items()} for row in vap_jahresdaten]),
             hide_index=True,width="stretch")
st.subheader("Staatliche Förderung und zusätzliche Steuererstattung pro Jahr")
st.caption("Zulagen fließen direkt ins Altersvorsorgedepot. Die zusätzliche Steuererstattung ergibt sich nur, wenn der Sonderausgabenabzug günstiger ist als die Zulagen allein.")
st.caption("§ 10a Abs. 1 Satz 6 EStG ab 2027: Der einmalige Berufseinsteigerbonus von 200 € wird dem AVD gutgeschrieben, aber bei Sonderausgabenabzug und Günstigerprüfung nicht als maßgebliche Zulage berücksichtigt. Zusätzliche Steuererstattung = max(0, tarifliche Steuerersparnis aus Eigenbeiträgen + Grund- und Kinderzulage minus Grund- und Kinderzulage).")
st.dataframe(pd.DataFrame([{
    "Alter":v["Alter"],
    "Grundzulage":euro(v["Grundzulage"]),
    "Kinderzulage":euro(v["Kinderzulage"]),
    "Berufseinsteigerbonus":euro(v["Berufseinsteigerbonus"]),
    "Sonderausgabenabzug (§ 10a)":euro(v["Sonderausgabenabzug"]),
    "Steuerersparnis vor Anrechnung":euro(v["Steuerersparnis vor Anrechnung"]),
    "Abzüglich maßgeblicher Zulagen (ohne Berufseinsteigerbonus)":euro(-v["Angerechnete Zulagen"]),
    "Zusätzliche Steuererstattung":euro(v["Zusätzlicher Steuerbonus"]),
    "Gesamtförderung":euro(v["Gesamtförderung"])
} for v in verlauf]),hide_index=True,width="stretch")
st.caption("AVD-Zwei-Topf-Modell: Geförderte Leistungen zu 100 % tariflich steuerpflichtig; "
           "ungeförderte Einlagen steuerfrei und 50 % des positiven Ertrags tariflich steuerpflichtig "
           "(Annahme: mindestens 12 Vertragsjahre und Auszahlung nach dem 62. Geburtstag). "
           "Die Auszahlungsphase wird monatlich simuliert, keine lebenslange Leibrente. "
           "Die Nachsteuerwerte am Ansparende bleiben eine separate vereinfachte Bewertung.")
st.warning("Modellgrenzen: Einkommensteuertarif nach Regierungsentwurf 2027, nicht endgültig verifizierte Rechtslage. Einzelveranlagung, konstantes zVE, vereinfachte Günstigerprüfung und Kindergeldzeiträume. Vorabpauschale mit konstantem angenommenem Basiszins und vereinfachter jahresbezogener Berechnung, jährlicher Sparer-Pauschbetrag, keine Kosten, keine Wiederanlage der zusätzlichen Steuerersparnis, ETF-Teilverkauf zur Steuerfinanzierung in der Ansparphase weiterhin mit proportionaler Kostenbasis (vereinfachte Näherung); FIFO-Tranchen für die Auszahlungsphase, einstellbare Rendite im Ruhestand. Kein Splittingtarif und keine Kirchensteuer. Soli auf tarifliche Einkommensteuer mit Freigrenze und Milderungszone (Einzelveranlagung); Kinderfreibeträge für die Soli-Bemessung nicht gesondert modelliert.")


st.subheader("Was passiert mit den Steuererstattungen? Vier Varianten")
st.caption("A: Steuererstattungen unverzinst behalten | B: auf Tagesgeld anlegen | C: in einen zusätzlichen ETF investieren | "
           "D: im Altersvorsorgedepot wiederanlegen, zunächst freies Förderbudget bis 1.800 € Eigenbeiträge jährlich, Rest ungefördert. "
           "Steuererstattungen werden erst im Folgejahr investiert.")
letzte = verlauf_szenarien[-1]
labels = {"A":"A · Unverzinst", "B":"B · Tagesgeld", "C":"C · Privater ETF", "D":"D · AVD-Wiederanlage"}
st.dataframe(pd.DataFrame([{"Szenario":labels[k], "Nettovermögen gesamt":euro(letzte[k]),
    "Differenz zum privaten ETF":euro(letzte[k]-letzte["ETF"])} for k in ("A","B","C","D")]),
    hide_index=True, width="stretch", height=185)
st.caption(f"Szenario D: zusätzliche geförderte Eigenbeiträge {euro(einlagen['D_gefoerdert'])}, "
           f"ungeförderte Eigenbeiträge {euro(einlagen['D_ungefoerdert'])}, "
           f"zusätzliche Grundzulagen {euro(d_zulagen)}.")
st.caption(f"Ausgewähltes Szenario im Nachsteuerdiagramm: {wiederanlage}. Die Tabelle zeigt weiterhin alle vier Varianten.")
st.warning("Wissenschaftliche Modellgrenzen der Wiederanlage: B und C verwenden den Pauschbetrag jeweils innerhalb ihrer eigenen AVD-Alternative; "
           "C berücksichtigt eine vereinfachte Vorabpauschale des zweiten ETF; unterjährige Käufe und Steuerfinanzierungsverkäufe bleiben angenähert. "
           "Bei D wird die Förderlücke anhand der regulären Jahresbeiträge berechnet; Rückerstattungen und zusätzliche Förderwirkungen "
           "werden vereinfacht mit Jahresverzug modelliert. Die Besteuerung ungeförderter AVD-Erträge ist eine konservative "
           "Modellannahme, keine abschließende Anwendung von § 22 Nr. 5 EStG. "
           "Die Szenarien sind deshalb Sensitivitätsrechnungen, keine steuerrechtlich validierten Endergebnisse.")
