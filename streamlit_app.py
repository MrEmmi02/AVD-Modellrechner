"""Streamlit-App: Illustrativer Vergleich AVD / privater Aktien-ETF ab 2027.
Start: streamlit run streamlit_altersvorsorgedepot.py
Abhängigkeit: streamlit (pip install streamlit)
"""
import streamlit as st

st.set_page_config(page_title="Altersvorsorgedepot-Rechner", layout="wide")
st.title("Altersvorsorgedepot vs. privates ETF-Depot")
st.caption("Modellrechnung auf Grundlage des Altersvorsorgereformgesetzes (BGBl. 2026 I Nr. 156), Förderung ab 2027")

with st.sidebar:
    st.header("Annahmen")
    beitrag = st.number_input("Eigenbeitrag monatlich (€)", min_value=0.0, max_value=150.0, value=150.0, step=10.0)
    rendite = st.number_input("Effektive Jahresrendite (%)", min_value=-99.0, max_value=100.0, value=6.0, step=0.5)
    start = st.number_input("Alter bei Depotbeginn", min_value=18, max_value=69, value=35)
    rente = st.number_input("Rentenbeginn (Alter)", min_value=max(65, start+1), max_value=70, value=max(67, start+1))
    ende = st.number_input("Auszahlung bis Alter", min_value=max(85, rente+1), max_value=110, value=max(90, rente+1))
    kinderzahl = st.number_input("Anzahl Kinder", min_value=0, max_value=20, value=0)
    kinder = []
    for i in range(kinderzahl):
        with st.expander(f"Kind {i+1}", expanded=True):
            alter = st.number_input("Alter bei Depotbeginn (negativ = Geburt in Zukunft)", -70, 60, 0, key=f"alter_{i}")
            anspruch_bis = st.number_input("Angenommener Kindergeldanspruch bis Alter", 1, 25, 18, key=f"bis_{i}")
            kinder.append((alter, anspruch_bis))

jahre = rente-start
monate = jahre*12
zins = (1+rendite/100)**(1/12)-1
av = etf = gesamtzulagen = 0.0
jahreswerte = []
for jahr in range(jahre):
    for _ in range(12):
        av = av*(1+zins)+beitrag
        etf = etf*(1+zins)+beitrag
    aktiv = sum(1 for alter, bis in kinder if alter+jahr < bis and alter+jahr+1 > 0)
    jb = beitrag*12
    grund = (.5*min(jb, 360)+.25*min(max(jb-360, 0), 1440)) if jb >= 120 else 0.0
    kz = aktiv*min(jb, 300) if jb >= 120 else 0.0
    bonus = 200.0 if jahr == 0 and start < 25 and jb >= 120 else 0.0
    zulage = grund+kz+bonus
    av += zulage  # Vereinfachung: Gutschrift zum Jahresende.
    gesamtzulagen += zulage
    jahreswerte.append({"Jahr": jahr+1, "Alter": start+jahr+1, "Kinder mit Anspruch": aktiv,
                        "Grundzulage (€)": grund, "Kinderzulage (€)": kz,
                        "Bonus (€)": bonus, "AVD (€)": round(av,2), "ETF (€)": round(etf,2)})
eigen = beitrag*monate
etf_steuer = max(0.0, etf-eigen)*.70*.25*1.055

def euro(w):
    return f"{w:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")

st.info(f"Ansparphase: **{jahre} Jahre** | Auszahlungsphase: **{ende-rente} Jahre** | Monatliche Einzahlung: **{euro(beitrag)}**")
c1,c2,c3,c4=st.columns(4)
c1.metric("Eigenbeiträge", euro(eigen))
c2.metric("Zulagen insgesamt", euro(gesamtzulagen))
c3.metric("AVD vor Steuern", euro(av))
c4.metric("ETF vor Steuern", euro(etf))
st.subheader("Vergleich nach Steuern")
rows=[]
for rate in (.20,.25,.42):
    av_netto=av*(1-rate)
    etf_netto=etf-etf_steuer
    rows.append({"Grenzsteuersatz":f"{rate:.0%}","AVD netto (€)":round(av_netto,2),
                 "ETF netto (€)":round(etf_netto,2),"Vorteil AVD (€)":round(av_netto-etf_netto,2),
                 "AVD mtl. netto (€)":round(av_netto/(12*(ende-rente)),2),
                 "ETF mtl. netto (€)":round(etf_netto/(12*(ende-rente)),2)})
st.dataframe(rows, use_container_width=True, hide_index=True)
st.subheader("Vermögensentwicklung")
st.line_chart({"Altersvorsorgedepot": [v["AVD (€)"] for v in jahreswerte],
               "ETF-Depot": [v["ETF (€)"] for v in jahreswerte]}, x_label="Ansparjahr", y_label="Depotwert (€)")
st.subheader("Jährliche Förderung und Depotwerte")
st.dataframe(jahreswerte, use_container_width=True, hide_index=True)
st.warning("Vereinfachtes wissenschaftliches Modell: Unterstellt unmittelbare Förderberechtigung. "
           "Kindergeldzeiträume sind Annahmen; Zulagen werden zum Jahresende investiert. "
           "Beim geförderten AVD wird die gesamte Auszahlung pauschal zum Szenario-Grenzsteuersatz besteuert; "
           "beim ETF nur der Gewinn mit 30 % Teilfreistellung, 25 % Kapitalertragsteuer und Soli. "
           "Keine progressive Einkommensteuer, Günstigerprüfung, Vorabpauschale, Sparer-Pauschbetrag, "
           "Kosten oder Rendite während der Auszahlung. Keine individuelle Steuerberatung.")
