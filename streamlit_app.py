import streamlit as st
import pandas as pd

st.set_page_config(page_title="AVD-Modellrechner", layout="wide")
st.title("Altersvorsorgedepot vs. privates ETF-Depot")
st.caption("Illustrativer Vergleich ab 2027 | Deutsche Zahlenformatierung")

def euro(x):
    return f"{x:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")

with st.sidebar:
    st.header("Modellannahmen")
    beitrag = st.number_input("Monatlicher Eigenbeitrag (€)", min_value=0.0, value=150.0, step=25.0, format="%.2f", help="Keine technische Eingabeobergrenze. AVD-Vertragsgrenze und Förderhöchstbetrag werden gesondert angezeigt.")
    rendite = st.number_input("Effektive Jahresrendite (%)", -99.0, 100.0, 6.0, step=0.5)
    start = st.number_input("Alter bei Depotbeginn", 18, 69, 35)
    rente = st.number_input("Rentenbeginn (Alter)", min_value=max(65,start+1), max_value=70, value=max(67,start+1))
    ende = st.number_input("Auszahlung bis Alter", min_value=max(85,rente+1), max_value=110, value=max(90,rente+1))
    anzahl = st.number_input("Anzahl Kinder", 0, 20, 0)
    kinder=[]
    for i in range(anzahl):
        with st.expander(f"Kind {i+1}", expanded=True):
            alter = st.number_input("Alter bei Depotbeginn (negativ = künftige Geburt)", -70, 60, 0, key=f"alter_{i}")
            bis = st.number_input("Angenommenes Ende des Kindergeldanspruchs (Alter)", 1, 25, 18, key=f"bis_{i}")
            kinder.append((alter,bis))

if beitrag > 570:
    st.warning("Der eingegebene Eigenbeitrag überschreitet 6.840 € jährlich (570 € monatlich). Der Überschuss kann nicht als regulärer Beitrag in einen solchen zertifizierten AVD-Vertrag eingezahlt werden. Für Beträge über 570 € monatlich wird ausdrücklich ein hypothetisches AVD-Szenario außerhalb der gesetzlichen Vertragsgrenze berechnet. Beide Depots erhalten denselben Eigenbeitrag; die staatliche Förderung bleibt auf die gesetzliche Förderbasis begrenzt.")
av_beitrag = beitrag  # Hypothetisches Szenario oberhalb 570 EUR/Monat
jahre=rente-start
zins=(1+rendite/100)**(1/12)-1
av=etf=zulagen=0.0
verlauf=[]
for jahr in range(jahre):
    for _ in range(12):
        av=av*(1+zins)+av_beitrag
        etf=etf*(1+zins)+beitrag
    aktiv=sum(1 for alter,bis in kinder if alter+jahr < bis and alter+jahr+1 > 0)
    foerderbasis=min(av_beitrag*12,1800)  # Förderung gedeckelt, auch bei höherer Einzahlung
    grund=(.5*min(foerderbasis,360)+.25*min(max(foerderbasis-360,0),1440)) if foerderbasis>=120 else 0.0
    kind=aktiv*min(foerderbasis,300) if foerderbasis>=120 else 0.0
    bonus=200.0 if jahr==0 and start<25 and foerderbasis>=120 else 0.0
    av+=grund+kind+bonus
    zulagen+=grund+kind+bonus
    etf_eigen=beitrag*12*(jahr+1)
    etf_tax=max(0.0,etf-etf_eigen)*.70*.25*1.055
    verlauf.append({"Jahr":jahr+1,"Alter":start+jahr+1,"Kinder":aktiv,"Grundzulage":grund,"Kinderzulage":kind,"Bonus":bonus,"AVD brutto":av,"ETF brutto":etf,"AVD 20 %":av*.80,"AVD 25 %":av*.75,"AVD 42 %":av*.58,"ETF nach Steuern":etf-etf_tax})

eigen_av=av_beitrag*12*jahre
eigen_etf=beitrag*12*jahre
etf_steuer=max(0,etf-eigen_etf)*.70*.25*1.055
st.info(f"Ansparphase: **{jahre} Jahre** | Auszahlung: **{ende-rente} Jahre** | AVD-Eigenbeitrag: **{euro(av_beitrag)} / Monat** | ETF-Eigenbeitrag: **{euro(beitrag)} / Monat**")
c1,c2,c3,c4=st.columns(4)
c1.metric("AVD-Eigenbeiträge",euro(eigen_av))
c2.metric("Zulagen insgesamt",euro(zulagen))
c3.metric("AVD vor Steuern",euro(av))
c4.metric("ETF vor Steuern",euro(etf))
st.subheader("Vergleich nach Steuern am Rentenbeginn")
rows=[]
for rate in (.20,.25,.42):
    av_n=av*(1-rate)
    etf_n=etf-etf_steuer
    rows.append({"Grenzsteuersatz":f"{rate:.0%}","AVD netto":euro(av_n),"ETF netto":euro(etf_n),"Vorteil AVD":euro(av_n-etf_n),"AVD mtl. netto":euro(av_n/(12*(ende-rente))),"ETF mtl. netto":euro(etf_n/(12*(ende-rente)))})
st.dataframe(rows,hide_index=True,use_container_width=True)
df=pd.DataFrame(verlauf).set_index("Jahr")
st.subheader("Vermögensentwicklung vor Steuern")
st.line_chart(df[["AVD brutto","ETF brutto"]],x_label="Ansparjahr",y_label="Vermögen (€)")
st.subheader("Steuerlicher Vergleich: Entwicklung des hypothetischen Nettovermögens")
st.caption("Vier Linien: AVD mit 20 %, 25 % und 42 % pauschaler Steuer sowie privates ETF-Depot nach vereinfachter Kapitalertragsteuer. Berechnung jeweils zum Jahresende bei fiktiver vollständiger Auszahlung/Veräußerung.")
st.line_chart(df[["AVD 20 %","AVD 25 %","AVD 42 %","ETF nach Steuern"]],x_label="Ansparjahr",y_label="Vermögen nach Steuern (€)")
st.subheader("Jährliche Detailentwicklung")
geldspalten={"Grundzulage","Kinderzulage","Bonus","AVD brutto","ETF brutto","AVD 20 %","AVD 25 %","AVD 42 %","ETF nach Steuern"}
st.dataframe([{k:(euro(v) if k in geldspalten else v) for k,v in row.items()} for row in verlauf],hide_index=True,use_container_width=True)
st.warning("Modellgrenzen: unterstellte unmittelbare Förderberechtigung, vereinfachte Kinderzeiträume, Zulagen am Jahresende. AVD-Auszahlungen aus vollständig gefördertem Vermögen werden pauschal auf den gesamten Betrag besteuert; ETF nur auf den Gewinn (30 % Teilfreistellung, 25 % Kapitalertragsteuer zzgl. Soli). Keine progressive Einkommensteuer, Günstigerprüfung, Vorabpauschale, Sparer-Pauschbetrag, Kosten oder Rendite in der Auszahlungsphase. Bei Einzahlungen über 570 € monatlich ist das AVD-Szenario ausdrücklich hypothetisch und bildet keinen zulässigen zertifizierten Vertrag ab.")
