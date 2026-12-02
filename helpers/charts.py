"""Presentation charts for the Orange Bookinator.

Every chart is built from the current table, so Eyal's edits to the
Crystalline / Amorphous / Salt flags flow straight into the graphics.
Patents whose Google Patents lookup failed have blank flags and are not
counted as solid-form patents.
"""

import altair as alt
import pandas as pd
import streamlit as st

# Brand palette, checked with the palette validator: teal always means "solid form",
# cool gray means everything else. Teal is the firm's logo teal, deepened to pass the
# chroma and 3:1 contrast checks on white.
TEAL = "#0094AB"         # solid-form / salt marks
GRAY = "#B9C3CB"         # other listed patents
GRAY_DARK = "#7F8D99"    # compound-patent dots (needs to read against the gray connector)
TEXT_SECONDARY = "#4F6273"
NAVY = "#092241"

FORM_TYPES = ["SF", "Crystalline", "Salt", "Amorphous", "Cocrystal"]
FORM_LABELS = {"SF": "Any solid form", "Crystalline": "Crystalline", "Salt": "Salt", "Amorphous": "Amorphous",
               "Cocrystal": "Cocrystal"}


def _flag(df, col):
    if col not in df.columns:
        return pd.Series(False, index=df.index)
    return df[col].fillna(False).astype(bool)


def _date(series):
    return pd.to_datetime(series, format="%b %d, %Y", errors="coerce")


# ---------------------------------------------------------------------------
# Summary numbers
# ---------------------------------------------------------------------------

def summary(df, not_in_ob, no_patents):
    drugs = df["Drug Name"].nunique()
    sf_drugs = df.loc[_flag(df, "SF"), "Drug Name"].nunique()
    return {
        "approvals": drugs + len(not_in_ob) + len(no_patents),
        "drugs": drugs,
        "patents": df["Patent Number"].nunique(),
        "sf_patents": df.loc[_flag(df, "SF"), "Patent Number"].nunique(),
        "sf_drugs": sf_drugs,
        "sf_share": sf_drugs / drugs if drugs else 0,
        "unread": df.loc[df["Lookup Status"] != "OK", "Patent Number"].nunique(),
    }


# ---------------------------------------------------------------------------
# Chart 1: drugs with each kind of solid-form patent
# ---------------------------------------------------------------------------

def form_share_data(df):
    drugs = df["Drug Name"].nunique()
    rows = []
    for col in FORM_TYPES:
        n = df.loc[_flag(df, col), "Drug Name"].nunique()
        share = n / drugs if drugs else 0
        rows.append({"Type": FORM_LABELS[col], "Drugs": n, "Share": share,
                     "Label": f"{n} of {drugs} ({share:.0%})"})
    return pd.DataFrame(rows)


def form_share_chart(data):
    order = list(data["Type"])
    base = alt.Chart(data).encode(
        y=alt.Y("Type:N", sort=order, title=None,
                scale=alt.Scale(paddingInner=0.45, paddingOuter=0.2),
                axis=alt.Axis(labelLimit=200, labelFontSize=13, ticks=False, domain=False)),
        x=alt.X("Share:Q", title="Share of novel drugs with listed patents",
                scale=alt.Scale(domain=[0, 1.25], nice=False),
                axis=alt.Axis(format="%", values=[0, 0.25, 0.5, 0.75, 1])),
        tooltip=[alt.Tooltip("Type:N"), alt.Tooltip("Drugs:Q", title="Drugs"),
                 alt.Tooltip("Share:Q", format=".0%", title="Share of drugs")],
    )
    bars = base.mark_bar(color=TEAL, cornerRadiusEnd=4)
    labels = base.mark_text(align="left", dx=8, color=TEXT_SECONDARY, fontSize=13).encode(text="Label:N")
    return (bars + labels).properties(
        height=alt.Step(48),
        title=alt.TitleParams("Novel drugs with a listed solid-form patent", offset=14),
    )


# ---------------------------------------------------------------------------
# Chart 2: listed patents per drug, solid-form vs other
# ---------------------------------------------------------------------------

def patents_per_drug_data(df, top=20):
    per_patent = df.drop_duplicates(["Drug Name", "Patent Number"])
    counts = (
        per_patent.assign(Category=_flag(per_patent, "SF").map({True: "Solid-form patents", False: "Other listed patents"}))
        .groupby(["Drug Name", "Category"]).size().rename("Patents").reset_index()
    )
    totals = counts.groupby("Drug Name")["Patents"].sum().sort_values(ascending=False)
    keep = list(totals.index if top is None else totals.index[:top])
    counts = counts[counts["Drug Name"].isin(keep)]
    counts["Total"] = counts["Drug Name"].map(totals)
    return counts, keep


def patents_per_drug_chart(data, order):
    return (
        alt.Chart(data)
        .mark_bar()
        .encode(
            y=alt.Y("Drug Name:N", sort=order, title=None,
                    scale=alt.Scale(paddingInner=0.3),
                    axis=alt.Axis(labelLimit=220, ticks=False, domain=False)),
            x=alt.X("Patents:Q", stack=True, title="Orange Book-listed patents",
                    axis=alt.Axis(tickMinStep=1, format="d")),
            color=alt.Color("Category:N",
                            scale=alt.Scale(domain=["Solid-form patents", "Other listed patents"], range=[TEAL, GRAY]),
                            legend=alt.Legend(orient="top", title=None)),
            order=alt.Order("Category:N", sort="descending"),
            tooltip=[alt.Tooltip("Drug Name:N"), alt.Tooltip("Category:N"),
                     alt.Tooltip("Patents:Q"), alt.Tooltip("Total:Q", title="All listed patents")],
        )
        .properties(height=alt.Step(26), title=alt.TitleParams("Listed patents per drug", offset=14))
    )


# ---------------------------------------------------------------------------
# Chart 3: latest compound-patent expiry vs latest solid-form patent expiry
# ---------------------------------------------------------------------------

def expiry_gap_data(df, top=None):
    """One row per drug that has both a compound patent and a solid-form patent.

    Compound patent: drug-substance (DS) patent not flagged as solid form.
    Dates are base patent expirations, without pediatric exclusivity.
    """
    d = df.drop_duplicates(["Drug Name", "Patent Number"]).copy()
    d["Expires"] = _date(d["Expiration Date"])
    sf = _flag(d, "SF")
    compound = d[d["DS"].fillna(False).astype(bool) & ~sf & d["Lookup Status"].eq("OK")]
    solid = d[sf]
    rows = []
    for drug in sorted(set(compound["Drug Name"]) & set(solid["Drug Name"])):
        c = compound[compound["Drug Name"] == drug].sort_values("Expires").iloc[-1]
        s = solid[solid["Drug Name"] == drug].sort_values("Expires").iloc[-1]
        if pd.isna(c["Expires"]) or pd.isna(s["Expires"]):
            continue
        gap = (s["Expires"] - c["Expires"]).days / 365.25
        rows.append({"Drug Name": drug, "Compound": c["Expires"], "Compound patent": f"US{c['Patent Number']}",
                     "Solid form": s["Expires"], "Solid-form patent": f"US{s['Patent Number']}",
                     "Years": round(gap, 1), "Label": f"{gap:+.1f} yrs"})
    data = pd.DataFrame(rows)
    if data.empty:
        return data
    # Largest gap first: the drugs whose solid-form patents outlast the compound patent the longest
    data = data.sort_values("Years", ascending=False)
    return data if top is None else data.head(top)


def expiry_gap_chart(data):
    order = list(data.sort_values("Years", ascending=False)["Drug Name"])
    points = pd.concat([
        data.assign(**{"Patent type": "Latest compound patent", "Date": data["Compound"],
                       "Patent": data["Compound patent"]}),
        data.assign(**{"Patent type": "Latest solid-form patent", "Date": data["Solid form"],
                       "Patent": data["Solid-form patent"]}),
    ])
    y = alt.Y("Drug Name:N", sort=order, title=None, axis=alt.Axis(labelLimit=220, ticks=False, domain=False))
    lo = min(data["Compound"].min(), data["Solid form"].min()) - pd.DateOffset(months=6)
    hi = max(data["Compound"].max(), data["Solid form"].max()) + pd.DateOffset(months=24)
    x_scale = alt.Scale(domain=[lo.isoformat(), hi.isoformat()])
    rule = alt.Chart(data).mark_rule(color="#D9E2E8", strokeWidth=3).encode(y=y, x=alt.X("Compound:T", scale=x_scale), x2="Solid form:T")
    dots = alt.Chart(points).mark_circle(size=110, opacity=1).encode(
        y=y,
        x=alt.X("Date:T", title="Patent expiration (excluding pediatric exclusivity)", axis=alt.Axis(format="%Y"), scale=x_scale),
        color=alt.Color("Patent type:N",
                        scale=alt.Scale(domain=["Latest compound patent", "Latest solid-form patent"],
                                        range=[GRAY_DARK, TEAL]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("Drug Name:N"), alt.Tooltip("Patent type:N"), alt.Tooltip("Patent:N"),
                 alt.Tooltip("Date:T", format="%b %d, %Y", title="Expires"),
                 alt.Tooltip("Years:Q", title="Solid-form minus compound (yrs)")],
    )
    data = data.assign(End=data[["Compound", "Solid form"]].max(axis=1))
    labels = alt.Chart(data).mark_text(align="left", dx=10, color=TEXT_SECONDARY).encode(
        y=y, x=alt.X("End:T", scale=x_scale), text="Label:N")
    return (rule + dots + labels).properties(
        height=alt.Step(32),
        title=alt.TitleParams("Latest solid-form patent vs. latest compound patent", offset=14),
    )


# ---------------------------------------------------------------------------
# Chart 4 (year ranges only): share of drugs with a solid-form patent by year
# ---------------------------------------------------------------------------

def by_year_data(df):
    rows = []
    for year, g in df.groupby("Approval_Year"):
        drugs = g["Drug Name"].nunique()
        n = g.loc[_flag(g, "SF"), "Drug Name"].nunique()
        share = n / drugs if drugs else 0
        rows.append({"Year": str(year), "Drugs": drugs, "With solid-form patent": n,
                     "Share": share, "Label": f"{share:.0%} ({n}/{drugs})"})
    return pd.DataFrame(rows)


def by_year_chart(data):
    base = alt.Chart(data).encode(
        x=alt.X("Year:N", title="FDA approval year", axis=alt.Axis(labelAngle=0),
                scale=alt.Scale(paddingInner=0.55, paddingOuter=0.3)),
        y=alt.Y("Share:Q", title="Share of drugs with a listed solid-form patent",
                axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
        tooltip=[alt.Tooltip("Year:N"), alt.Tooltip("With solid-form patent:Q"),
                 alt.Tooltip("Drugs:Q", title="Drugs with listed patents"),
                 alt.Tooltip("Share:Q", format=".0%")],
    )
    bars = base.mark_bar(color=TEAL, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
    labels = base.mark_text(dy=-8, color=TEXT_SECONDARY).encode(text="Label:N")
    return (bars + labels).properties(height=320, title=alt.TitleParams("Novel drugs with a listed solid-form patent, by approval year", offset=24))



# ---------------------------------------------------------------------------
# Chart 5: listed patents by issue date, one solid-form category highlighted
# ---------------------------------------------------------------------------

OTHER_SERIES = "Other listed patents"


def _series_name(category):
    return "Solid-form patents" if category == "SF" else f"{FORM_LABELS[category]} patents"


def issue_dates(df, category="SF"):
    """One row per unique patent with its issue date and whether it is in the category."""
    d = df.drop_duplicates("Patent Number").copy()
    d["Issued"] = pd.to_datetime(d.get("Issue Date"), errors="coerce")
    d["in_category"] = _flag(d, category)
    return d


def default_granularity(df, category="SF"):
    """Month when the category's patents issued within two years of each other, else year."""
    d = issue_dates(df, category)
    dates = d.loc[d["in_category"], "Issued"].dropna()
    if dates.empty:
        dates = d["Issued"].dropna()
    if dates.empty:
        return "Year"
    return "Month" if (dates.max() - dates.min()).days <= 731 else "Year"


def patents_over_time_data(df, granularity="Year", category="SF"):
    """Unique listed patents per issue period, split into the category and everything else.

    Every period between the first and last issue date appears, including
    empty ones. Returns (long-format data, periods in order, patents with
    no readable issue date).
    """
    series = _series_name(category)
    d = issue_dates(df, category)
    undated = d.loc[d["Issued"].isna(), "Patent Number"].tolist()
    d = d[d["Issued"].notna()]
    if d.empty:
        return pd.DataFrame(columns=["Period", "Series", "Patents", series, "All listed"]), [], undated
    if granularity == "Month":
        d["Period"] = d["Issued"].dt.strftime("%b %Y")
        span = pd.period_range(d["Issued"].min(), d["Issued"].max(), freq="M")
        periods = [p.strftime("%b %Y") for p in span]
    else:
        d["Period"] = d["Issued"].dt.year.astype(str)
        periods = [str(y) for y in range(d["Issued"].dt.year.min(), d["Issued"].dt.year.max() + 1)]
    hits = d[d["in_category"]].groupby("Period").size()
    total = d.groupby("Period").size()
    rows = []
    for period in periods:
        n_hit, n_all = int(hits.get(period, 0)), int(total.get(period, 0))
        for name, n in ((series, n_hit), (OTHER_SERIES, n_all - n_hit)):
            rows.append({"Period": period, "Series": name, "Patents": n, series: n_hit, "All listed": n_all})
    return pd.DataFrame(rows), periods, undated


def patents_over_time_chart(data, periods, granularity, category="SF"):
    series = _series_name(category)
    many = len(periods) > 24
    title = f"Patent issue {granularity.lower()}"
    if many:
        # Long monthly span: one thin bar per month, labeled only at each January
        axis = alt.Axis(labelExpr="indexof(datum.label, 'Jan') == 0 ? substring(datum.label, 4) : ''",
                        labelAngle=0, labelOverlap=False, ticks=False)
        padding = 0.25
    else:
        # Up to 24 periods: one labeled column each, with gaps between bars
        axis = alt.Axis(labelAngle=-45 if granularity == "Month" else 0)
        padding = 0.35
    x = alt.X("Period:N", sort=periods, title=title, scale=alt.Scale(paddingInner=padding), axis=axis)
    bars = alt.Chart(data).mark_bar().encode(
        x=x,
        y=alt.Y("Patents:Q", stack=True, title="Orange Book-listed patents issued",
                axis=alt.Axis(tickMinStep=1, format="d")),
        color=alt.Color("Series:N", scale=alt.Scale(domain=[series, OTHER_SERIES], range=[TEAL, GRAY]),
                        legend=alt.Legend(orient="top", title=None)),
        order=alt.Order("Series:N", sort="descending" if series > OTHER_SERIES else "ascending"),
        tooltip=[alt.Tooltip("Period:N", title=f"Issue {granularity.lower()}"),
                 alt.Tooltip(f"{series}:Q"), alt.Tooltip("All listed:Q", title="All listed patents issued")],
    )
    highlighted = data[(data["Series"] == series) & (data["Patents"] > 0)]
    labels = alt.Chart(highlighted).mark_text(dy=-7, color=TEXT_SECONDARY, fontSize=11).encode(
        x=x, y=alt.Y("Patents:Q"), text="Patents:Q")
    layers = bars if many else bars + labels
    return layers.properties(
        height=340,
        title=alt.TitleParams(f"{series} by issue {granularity.lower()}", offset=14),
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _png(chart):
    """Slide-ready PNG: white background, 2x resolution, fixed width."""
    import vl_convert as vlc
    export = chart.properties(width=900).configure(background="white").configure_view(stroke=None)
    return vlc.vegalite_to_png(export.to_json(), scale=2)


def _show(chart, table, filename, key):
    try:
        st.altair_chart(chart, width="stretch")
    except TypeError:  # Streamlit versions before width= on charts
        st.altair_chart(chart, use_container_width=True)
    c1, c2 = st.columns([1, 4])
    try:
        c1.download_button("Download PNG", data=_png(chart), file_name=filename,
                           mime="image/png", key=f"png_{key}")
    except Exception as e:  # vl-convert missing or failed; the chart itself still shows
        c1.caption(f"PNG export unavailable: {e}")
    with c2.expander("Show data"):
        st.dataframe(table, hide_index=True, width="stretch")


def render_kpis(df, not_in_ob, no_patents):
    s = summary(df, not_in_ob, no_patents)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Novel approvals", s["approvals"], border=True)
    k2.metric("With listed patents", s["drugs"], border=True)
    k3.metric("Listed patents", s["patents"], help="Unique patent numbers", border=True)
    help_sf = ("Drugs with at least one listed patent flagged crystalline, amorphous, salt or cocrystal, "
               "as a share of drugs with listed patents. Reflects review edits.")
    if s["unread"]:
        help_sf += f" {s['unread']} patent(s) couldn't be read and aren't counted."
    k4.metric("With a solid-form patent", f"{s['sf_drugs']} ({s['sf_share']:.0%})", help=help_sf, border=True)


TOP_CHOICES = ["10", "20", "50", "All"]


def _top_n(label, key):
    """Segmented "Show" control; returns a count, or None for all."""
    choice = st.segmented_control(label, TOP_CHOICES, default="20", key=key) or "20"
    return None if choice == "All" else int(choice)


CHARTS = ["Solid-form share", "Patents over time", "Patents per drug", "Expiry: compound vs. solid form",
          "By approval year"]


def render_charts(df, years=None):
    years = sorted(years) if years else sorted(int(y) for y in df["Approval_Year"].unique())
    options = CHARTS if len(years) > 1 else CHARTS[:-1]
    choice = st.segmented_control("Chart", options, default=options[0], key="chart_choice",
                                  label_visibility="collapsed") or options[0]
    if choice not in options:
        choice = options[0]

    if choice == "Solid-form share":
        data = form_share_data(df)
        _show(form_share_chart(data), data.drop(columns=["Label"]), "solid_form_share.png", "share")
        st.caption("A drug counts once per type if any of its listed patents is flagged. "
                   "Any solid form means crystalline, amorphous, salt or cocrystal. A cocrystal also counts as crystalline.")
    elif choice == "Patents over time":
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        labels = {FORM_LABELS[c]: c for c in FORM_TYPES}
        chosen = c1.segmented_control("Show", list(labels), default="Any solid form", key="time_category") \
            or "Any solid form"
        category = labels[chosen]
        default = default_granularity(df, category)
        granularity = c2.segmented_control("Group by", ["Year", "Month"], default=default,
                                           key="time_granularity") or default
        data, periods, undated = patents_over_time_data(df, granularity, category)
        series = _series_name(category)
        if data.empty:
            st.info("No issue dates yet. Fetch again to read issue dates from Google Patents.")
        else:
            slug = series.lower().replace(" ", "_").replace("-", "_")
            _show(patents_over_time_chart(data, periods, granularity, category),
                  data[data["Series"] == series].drop(columns=["Series", "Patents"]),
                  f"{slug}_by_issue_date.png", "patents_time")
            note = ("Each patent counts once, in the period it issued, even if listed for several drugs. "
                    f"Teal marks {series.lower()}; gray marks the other listed patents for the same drugs.")
            if category == "SF":
                note += " Solid form means crystalline, amorphous, salt or cocrystal."
            if undated:
                note += f" {len(undated)} patent(s) without a readable issue date aren't shown."
            st.caption(note)
    elif choice == "Patents per drug":
        top = _top_n("Drugs shown", "per_drug_top")
        data, order = patents_per_drug_data(df, top)
        total = df.loc[df["Patent Number"].notna(), "Drug Name"].nunique()
        if data.empty:
            st.info("No listed patents to chart.")
        else:
            _show(patents_per_drug_chart(data, order), data, "patents_per_drug.png", "per_drug")
            if total > len(order):
                st.caption(f"Showing the {len(order)} drugs with the most listed patents, of {total} drugs "
                           f"with listed patents. Choose All to see every drug.")
            else:
                st.caption(f"All {total} drugs with listed patents.")
    elif choice == "Expiry: compound vs. solid form":
        top = _top_n("Drugs shown", "gap_top")
        everything = expiry_gap_data(df)
        data = everything if top is None else everything.head(top)
        if data.empty:
            st.info("No drug has both a compound patent and a solid-form patent listed.")
        else:
            table = data.assign(**{"Compound": data["Compound"].dt.date,
                                   "Solid form": data["Solid form"].dt.date}).drop(columns=["Label"])
            _show(expiry_gap_chart(data), table, "compound_vs_solid_form_expiry.png", "gap")
            if len(everything) > len(data):
                shown = (f"Showing the {len(data)} drugs with the largest gap, of {len(everything)} drugs "
                         f"with both a compound and a solid-form patent; choose All to see every drug.")
            else:
                shown = f"All {len(everything)} drugs with both a compound and a solid-form patent."
            st.caption(shown + " Compound patent means a drug-substance (DS) patent not flagged as a solid form. "
                       "Each line runs from the drug's latest-expiring compound patent to its "
                       "latest-expiring solid-form patent; the label gives the difference in years.")
    else:
        data = by_year_data(df)
        _show(by_year_chart(data), data.drop(columns=["Label"]), "solid_form_by_year.png", "year")
