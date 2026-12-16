"""Source-labelled calendar notices, never claims of observed institutional flow.

Exchange holiday coverage is explicitly limited to verified calendar years.
Unlisted VIX months are labelled rule-derived, not exchange-confirmed.
"""
from calendar import monthrange
from datetime import date, timedelta

OCC = "https://www.optionseducation.org/referencelibrary/expiration-calendar"
CBOE = "https://www.cboe.com/data/quotes/_vix/options"
CME = "https://www.cmegroup.com/trading/equity-index/rolldates.html"
NYSE = "https://www.nyse.com/trade/hours-calendars"
JPM = "https://am.jpmorgan.com/content/dam/jpm-am-aem/americas/us/en/supplemental/fund-announcement/hedged-equity-reset-faq-2021-series-v2.pdf"
JPM_PROSPECTUS = "https://www.sec.gov/Archives/edgar/data/1217286/000119312526433347/d350863d485bpos.htm"

# NYSE announced exchange holidays. Do not substitute a federal/bank calendar.
HOLIDAYS = {
    2026: {date.fromisoformat(x) for x in ["2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"]},
    2027: {date.fromisoformat(x) for x in ["2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"]},
}
VIX_CONFIRMED = {date.fromisoformat(x) for x in ["2026-12-16", "2027-01-20", "2027-02-17", "2027-03-17", "2027-04-21", "2027-05-18"]}


def business(day):
    if day.year not in HOLIDAYS:
        raise ValueError("Institutional holiday calendar needs annual review")
    return day.weekday() < 5 and day not in HOLIDAYS[day.year]


def previous_business(day):
    while not business(day):
        day -= timedelta(days=1)
    return day


def third_friday(year, month):
    first = date(year, month, 1)
    return first + timedelta(days=(4-first.weekday()) % 7 + 14)


def entries(year):
    if year not in HOLIDAYS:
        return []
    output = []
    for month in range(1, 13):
        day = previous_business(third_friday(year, month))
        quarter = month in (3, 6, 9, 12)
        title = "OPEX + période de Triple Witching" if quarter else "OPEX mensuelle"
        detail = ("Échéances d’options et période d’échéances trimestrielles. " if quarter else "Échéances mensuelles d’options. ")
        detail += "Les règlements AM/PM et fins de négociation diffèrent selon le produit; vérifier les contrats détenus."
        status = "Date des options selon calendrier OCC / jours fériés NYSE."
        if year == 2027 and month == 6:
            status = "Attention : options avancées au 17 juin (OCC); tableau CME affiche le 18 pour les futures. Dates par produit à reconfirmer."
        output.append({"id": f"opex:{day}", "day": day, "title": title,
                       "status": status, "detail": detail, "sources": [OCC, CME, NYSE] if quarter else [OCC, NYSE]})
        # VIX rule: 30 days before next month's third Friday; a holiday in
        # that SPX expiry moves the reference to the prior business day.
        next_year, next_month = (year+1, 1) if month == 12 else (year, month+1)
        if next_year in HOLIDAYS:
            reference = previous_business(third_friday(next_year, next_month))
            vix_day = previous_business(reference - timedelta(days=30))
            # An OCC December 2027 calendar conflicts with the generic rule.
            # Do not choose either date without a Cboe listing confirmation.
            if not (year == 2027 and month == 12):
                confirmed = vix_day in VIX_CONFIRMED
                output.append({"id": f"vix:{vix_day}", "day": vix_day, "title": "VIXpiration — échéance mensuelle VIX",
                    "status": "Date vérifiée Cboe." if confirmed else "Date indicative calculée selon la règle Cboe; à confirmer sur les séries cotées.",
                    "detail": "Options et futures VIX ont des heures de fin de négociation distinctes. Le règlement spécial VRO n’est pas le VIX spot. Vérifier le produit et l’avis de la bourse.",
                    "sources": [CBOE, "https://www.cboe.com/tradable-products/vix/vix-futures/specifications", "https://www.cboe.com/tradable-products/vix/vix-options/specifications"]})
        if quarter:
            reset = previous_business(date(year, month, monthrange(year, month)[1]))
            output.append({"id": f"jheqx:{reset}", "day": reset,
                "title": "JPMorgan JHEQX — renouvellement trimestriel attendu",
                "status": "Calendrier attendu selon le mécanisme du fonds; opération du jour non confirmée.",
                "detail": "Surveillance de fin de période de couverture. Aucun horaire d’exécution, strike, montant ou sens du marché n’est affirmé. Ce rappel ne confirme pas un flux observé.",
                "sources": [JPM, JPM_PROSPECTUS]})
    return output


def plan_institutional(now, tz):
    local = now.astimezone(tz)
    if local.minute >= 15 or local.hour not in (6, 18):
        return []
    target = local.date() + timedelta(days=1 if local.hour == 18 else 0)
    selected = [event for event in entries(target.year) if event["day"] == target]
    output = []
    when = "DEMAIN" if local.hour == 18 else "AUJOURD’HUI"
    for event in selected:
        text = (f"🏦 CALENDRIER INSTITUTIONNEL — {when}\n\n"
                f"{target.strftime('%d/%m/%Y')} — {event['title']}\n\n"
                f"{event['status']}\n\n{event['detail']}\n\n"
                "Repositionnements et variations de liquidité possibles; aucune direction ni hausse de volatilité garantie.\n\n"
                "Rappel en heure du Québec. Sources :\n" + "\n".join(event["sources"]))
        output.append((f"institutional:{event['id']}:{local.hour}", text))
    # Operational warnings, not invented expiry alerts for unknown dates.
    if local.hour == 6 and (target.year not in HOLIDAYS or target == date(2027, 12, 1)):
        key = f"institutional:calendar-review:{target.year}"
        output.append((key, "⚙️ Calendrier institutionnel à revalider : les échéances non confirmées seront suspendues. "
                       "Décembre 2027 VIX présente une divergence entre calendriers; aucune date ne sera annoncée comme certaine sans confirmation Cboe. "
                       "Les annonces économiques USD continuent indépendamment.\n" + OCC + "\n" + CBOE))
    return output
