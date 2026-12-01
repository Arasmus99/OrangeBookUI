"""Presentation charts for the Orange Bookinator.

Every chart is built from the current table, so Eyal's edits to the
Crystalline / Amorphous / Salt flags flow straight into the graphics.
Patents whose Google Patents lookup failed have blank flags and are not
counted as solid-form patents.
"""

import altair as alt
import pandas as pd
import streamlit as st

# Validated reference palette (light mode); slot 1 blue carries single-series charts
BLUE = "#257de0"
BLUE_LIGHT = "#84b9f3"   # ordinal step 250: lighter end of the dumbbell
BLUE_DARK = "#1757ac"    # ordinal step 600: darker end of the dumbbell
GRAY = "#b4b4b4"         # de-emphasized "other" segment
TEXT_SECONDARY = "#666666"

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
        y=alt.Y("Type:N", sort=order, title=None, axis=alt.Axis(labelLimit=200)),
        x=alt.X("Drugs:Q", title="Novel drugs with at least one such listed patent",
                axis=alt.Axis(tickMinStep=1, format="d"),
                scale=alt.Scale(domain=[0, max(1, data["Drugs"].max()) * 1.2])),
        tooltip=[alt.Tooltip("Type:N"), alt.Tooltip("Drugs:Q", title="Drugs"),
                 alt.Tooltip("Share:Q", format=".0%", title="Share of drugs")],
    )
    bars = base.mark_bar(color=BLUE, size=22, cornerRadiusEnd=4)
    labels = base.mark_text(align="left", dx=6, color=TEXT_SECONDARY).encode(text="Label:N")
    return (bars + labels).properties(height=4 * 42, title=alt.TitleParams("Novel drugs with a listed solid-form patent", offset=14))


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
        .mark_bar(size=16)
        .encode(
            y=alt.Y("Drug Name:N", sort=order, title=None, axis=alt.Axis(labelLimit=220)),
            x=alt.X("Patents:Q", stack=True, title="Orange Book-listed patents",
                    axis=alt.Axis(tickMinStep=1, format="d")),
            color=alt.Color("Category:N",
                            scale=alt.Scale(domain=["Solid-form patents", "Other listed patents"], range=[BLUE, GRAY]),
                            legend=alt.Legend(orient="top", title=None)),
            order=alt.Order("Category:N", sort="descending"),
            tooltip=[alt.Tooltip("Drug Name:N"), alt.Tooltip("Category:N"),
                     alt.Tooltip("Patents:Q"), alt.Tooltip("Total:Q", title="All listed patents")],
        )
        .properties(height=max(120, 26 * len(order)), title=alt.TitleParams("Listed patents per drug", offset=14))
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
    y = alt.Y("Drug Name:N", sort=order, title=None, axis=alt.Axis(labelLimit=220))
    lo = min(data["Compound"].min(), data["Solid form"].min()) - pd.DateOffset(months=6)
    hi = max(data["Compound"].max(), data["Solid form"].max()) + pd.DateOffset(months=24)
    x_scale = alt.Scale(domain=[lo.isoformat(), hi.isoformat()])
    rule = alt.Chart(data).mark_rule(color=GRAY, strokeWidth=2).encode(y=y, x=alt.X("Compound:T", scale=x_scale), x2="Solid form:T")
    dots = alt.Chart(points).mark_circle(size=110, opacity=1).encode(
        y=y,
        x=alt.X("Date:T", title="Patent expiration (excluding pediatric exclusivity)", axis=alt.Axis(format="%Y"), scale=x_scale),
        color=alt.Color("Patent type:N",
                        scale=alt.Scale(domain=["Latest compound patent", "Latest solid-form patent"],
                                        range=[BLUE_LIGHT, BLUE_DARK]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("Drug Name:N"), alt.Tooltip("Patent type:N"), alt.Tooltip("Patent:N"),
                 alt.Tooltip("Date:T", format="%b %d, %Y", title="Expires"),
                 alt.Tooltip("Years:Q", title="Solid-form minus compound (yrs)")],
    )
    data = data.assign(End=data[["Compound", "Solid form"]].max(axis=1))
    labels = alt.Chart(data).mark_text(align="left", dx=10, color=TEXT_SECONDARY).encode(
        y=y, x=alt.X("End:T", scale=x_scale), text="Label:N")
    return (rule + dots + labels).properties(
        height=max(120, 30 * len(order)),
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
        x=alt.X("Year:N", title="FDA approval year", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("Share:Q", title="Share of drugs with a listed solid-form patent",
                axis=alt.Axis(format="%"), scale=alt.Scale(domain=[0, 1])),
        tooltip=[alt.Tooltip("Year:N"), alt.Tooltip("With solid-form patent:Q"),
                 alt.Tooltip("Drugs:Q", title="Drugs with listed patents"),
                 alt.Tooltip("Share:Q", format=".0%")],
    )
    bars = base.mark_bar(color=BLUE, size=36, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
    labels = base.mark_text(dy=-8, color=TEXT_SECONDARY).encode(text="Label:N")
    return (bars + labels).properties(height=320, title=alt.TitleParams("Novel drugs with a listed solid-form patent, by approval year", offset=24))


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
        c1.download_button("📥 Download PNG", data=_png(chart), file_name=filename,
                           mime="image/png", key=f"png_{key}")
    except Exception as e:  # vl-convert missing or failed; the chart itself still shows
        c1.caption(f"PNG export unavailable: {e}")
    with c2.expander("Show data"):
        st.dataframe(table, hide_index=True, width="stretch")


def render_overview(df, not_in_ob, no_patents):
    s = summary(df, not_in_ob, no_patents)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Novel approvals", s["approvals"])
    k2.metric("With listed patents", s["drugs"])
    k3.metric("Listed patents", s["patents"], help="Unique patent numbers")
    k4.metric("Drugs with a solid-form patent", f"{s['sf_drugs']} ({s['sf_share']:.0%})",
              help="Share of drugs with listed patents")
    note = "Counts reflect the reviewed flags in the table below."
    if s["unread"]:
        note += f" {s['unread']} patent(s) could not be read and are not counted as solid-form patents."
    st.caption(note)

    tabs = ["Solid-form share", "Patents per drug", "Compound vs. solid-form expiry"]
    multi_year = df["Approval_Year"].nunique() > 1
    if multi_year:
        tabs.append("By approval year")
    t = st.tabs(tabs)

    with t[0]:
        data = form_share_data(df)
        _show(form_share_chart(data), data.drop(columns=["Label"]), "solid_form_share.png", "share")
        st.caption("A drug counts once per type if any of its listed patents is flagged. "
                   "Any solid form = crystalline, amorphous or salt.")
    with t[1]:
        data, order = patents_per_drug_data(df)
        if data.empty:
            st.info("No listed patents to chart.")
        else:
            _show(patents_per_drug_chart(data, order), data, "patents_per_drug.png", "per_drug")
            if df["Drug Name"].nunique() > len(order):
                st.caption(f"Top {len(order)} drugs by number of listed patents.")
    with t[2]:
        data = expiry_gap_data(df)
        if data.empty:
            st.info("No drug has both a compound patent and a solid-form patent listed.")
        else:
            table = data.assign(**{"Compound": data["Compound"].dt.date, "Solid form": data["Solid form"].dt.date}).drop(columns=["Label"])
            _show(expiry_gap_chart(data), table, "compound_vs_solid_form_expiry.png", "gap")
            st.caption("Compound patent = drug-substance (DS) patent not flagged as a solid form. "
                       "Each line runs from the drug's latest-expiring compound patent to its "
                       "latest-expiring solid-form patent; the label gives the difference in years.")
    if multi_year:
        with t[3]:
            data = by_year_data(df)
            _show(by_year_chart(data), data.drop(columns=["Label"]), "solid_form_by_year.png", "year")
