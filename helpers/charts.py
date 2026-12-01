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

FORM_TYPES = ["SF", "Crystalline", "Salt", "Amorphous"]
FORM_LABELS = {"SF": "Any solid form", "Crystalline": "Crystalline", "Salt": "Salt", "Amorphous": "Amorphous"}


def _flag(df, col):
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
    keep = list(totals.index[:top])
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

def expiry_gap_data(df):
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
    return pd.DataFrame(rows)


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
# Chart 5: listed patents by issue date, salt patents highlighted
# ---------------------------------------------------------------------------

SALT_SERIES = "Salt patents"
OTHER_SERIES = "Other listed patents"


def issue_dates(df):
    """One row per unique patent with its issue date and salt flag."""
    d = df.drop_duplicates("Patent Number").copy()
    d["Issued"] = pd.to_datetime(d.get("Issue Date"), errors="coerce")
    d["is_salt"] = _flag(d, "Salt")
    return d


def default_granularity(df):
    """Month when the salt patents issued within two years of each other, else year."""
    d = issue_dates(df)
    dates = d.loc[d["is_salt"], "Issued"].dropna()
    if dates.empty:
        dates = d["Issued"].dropna()
    if dates.empty:
        return "Year"
    return "Month" if (dates.max() - dates.min()).days <= 731 else "Year"


def salt_over_time_data(df, granularity="Year"):
    """Unique listed patents per issue period, split into salt and other.

    Every period between the first and last issue date appears, including
    empty ones. Returns (long-format data, periods in order, patents with
    no readable issue date).
    """
    d = issue_dates(df)
    undated = d.loc[d["Issued"].isna(), "Patent Number"].tolist()
    d = d[d["Issued"].notna()]
    if d.empty:
        return pd.DataFrame(columns=["Period", "Series", "Patents", "Salt patents", "All listed"]), [], undated
    if granularity == "Month":
        d["Period"] = d["Issued"].dt.strftime("%b %Y")
        span = pd.period_range(d["Issued"].min(), d["Issued"].max(), freq="M")
        periods = [p.strftime("%b %Y") for p in span]
    else:
        d["Period"] = d["Issued"].dt.year.astype(str)
        periods = [str(y) for y in range(d["Issued"].dt.year.min(), d["Issued"].dt.year.max() + 1)]
    salt = d[d["is_salt"]].groupby("Period").size()
    total = d.groupby("Period").size()
    rows = []
    for period in periods:
        n_salt, n_all = int(salt.get(period, 0)), int(total.get(period, 0))
        start = pd.to_datetime(period, format="%b %Y" if granularity == "Month" else "%Y")
        for series, n in ((SALT_SERIES, n_salt), (OTHER_SERIES, n_all - n_salt)):
            rows.append({"Period": period, "Date": start, "Series": series, "Patents": n,
                         "Salt patents": n_salt, "All listed": n_all})
    return pd.DataFrame(rows), periods, undated


def salt_over_time_chart(data, periods, granularity):
    many = len(periods) > 24
    title = f"Patent issue {granularity.lower()}"
    if many:
        # Long monthly span: true time axis so ticks land on year boundaries
        x = alt.X("yearmonth(Date):T", title=title,
                  axis=alt.Axis(format="%Y", tickCount="year", labelAngle=0, grid=False))
        bar_mark = alt.MarkDef(type="bar", width={"band": 0.75})
    else:
        # Up to 24 periods: one labeled column each, with gaps between bars
        x = alt.X("Period:N", sort=periods, title=title, scale=alt.Scale(paddingInner=0.35),
                  axis=alt.Axis(labelAngle=-45 if granularity == "Month" else 0))
        bar_mark = alt.MarkDef(type="bar")
    bars = alt.Chart(data).mark_bar(**{k: v for k, v in bar_mark.to_dict().items() if k != "type"}).encode(
        x=x,
        y=alt.Y("Patents:Q", stack=True, title="Orange Book-listed patents issued",
                axis=alt.Axis(tickMinStep=1, format="d")),
        color=alt.Color("Series:N", scale=alt.Scale(domain=[SALT_SERIES, OTHER_SERIES], range=[TEAL, GRAY]),
                        legend=alt.Legend(orient="top", title=None)),
        order=alt.Order("Series:N", sort="descending"),  # salt sits on the baseline
        tooltip=[alt.Tooltip("Period:N", title=f"Issue {granularity.lower()}"),
                 alt.Tooltip("Salt patents:Q"), alt.Tooltip("All listed:Q", title="All listed patents issued")],
    )
    salt_only = data[(data["Series"] == SALT_SERIES) & (data["Patents"] > 0)]
    labels = alt.Chart(salt_only).mark_text(dy=-7, color=TEXT_SECONDARY, fontSize=11).encode(
        x=x, y=alt.Y("Patents:Q"), text="Patents:Q")
    layers = bars if many else bars + labels
    return layers.properties(
        height=340,
        title=alt.TitleParams(f"Salt patents by issue {granularity.lower()}", offset=14),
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
    help_sf = ("Drugs with at least one listed patent flagged crystalline, amorphous or salt, "
               "as a share of drugs with listed patents. Reflects review edits.")
    if s["unread"]:
        help_sf += f" {s['unread']} patent(s) couldn't be read and aren't counted."
    k4.metric("With a solid-form patent", f"{s['sf_drugs']} ({s['sf_share']:.0%})", help=help_sf, border=True)


CHARTS = ["Solid-form share", "Salt patents over time", "Patents per drug", "Expiry: compound vs. solid form",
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
                   "Any solid form means crystalline, amorphous or salt.")
    elif choice == "Salt patents over time":
        default = default_granularity(df)
        granularity = st.segmented_control("Group by", ["Year", "Month"], default=default,
                                           key="salt_granularity") or default
        data, periods, undated = salt_over_time_data(df, granularity)
        if data.empty:
            st.info("No issue dates yet. Fetch again to read issue dates from Google Patents.")
        else:
            _show(salt_over_time_chart(data, periods, granularity), data[data["Series"] == SALT_SERIES]
                  .drop(columns=["Series", "Patents", "Date"]), "salt_patents_by_issue_date.png", "salt_time")
            note = ("Each patent counts once, in the period it issued, even if listed for several drugs. "
                    "Teal marks patents flagged Salt; gray marks the other listed patents for the same drugs.")
            if undated:
                note += f" {len(undated)} patent(s) without a readable issue date aren't shown."
            st.caption(note)
    elif choice == "Patents per drug":
        data, order = patents_per_drug_data(df)
        if data.empty:
            st.info("No listed patents to chart.")
        else:
            _show(patents_per_drug_chart(data, order), data, "patents_per_drug.png", "per_drug")
            if df["Drug Name"].nunique() > len(order):
                st.caption(f"Top {len(order)} drugs by number of listed patents.")
    elif choice == "Expiry: compound vs. solid form":
        data = expiry_gap_data(df)
        if data.empty:
            st.info("No drug has both a compound patent and a solid-form patent listed.")
        else:
            table = data.assign(**{"Compound": data["Compound"].dt.date,
                                   "Solid form": data["Solid form"].dt.date}).drop(columns=["Label"])
            _show(expiry_gap_chart(data), table, "compound_vs_solid_form_expiry.png", "gap")
            st.caption("Compound patent means a drug-substance (DS) patent not flagged as a solid form. "
                       "Each line runs from the drug's latest-expiring compound patent to its "
                       "latest-expiring solid-form patent; the label gives the difference in years.")
    else:
        data = by_year_data(df)
        _show(by_year_chart(data), data.drop(columns=["Label"]), "solid_form_by_year.png", "year")
