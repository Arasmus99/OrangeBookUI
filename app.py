import io
from datetime import datetime

import pandas as pd
import streamlit as st

from helpers.auth import require_login, logout
from helpers.charts import render_charts, render_kpis
from helpers.generate_merged_df import generate_merged_df, log

st.set_page_config(page_title="Orange Bookinator | Barash Law", page_icon="logo_mark.png",
                   layout="wide", initial_sidebar_state="expanded")
st.logo("firm_logo.png", size="large", icon_image="logo_mark.png")

# Header styles. Theme colors, fonts and radius live in .streamlit/config.toml.
st.markdown("""
<style>
[data-testid="stMainBlockContainer"], .block-container { padding-top: 2.5rem; }
.ob-title { font-size: 2.6rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1.1; color: #092241; }
.ob-rule { width: 56px; height: 4px; border-radius: 2px; background: #22B0BE; margin: 0.7rem 0 0.8rem; }
.ob-lede { font-size: 1.05rem; color: #4F6273; max-width: 68ch; margin: 0; }
.ob-lede strong { color: #092241; font-weight: 600; }
[data-testid="stSidebar"] p.ob-signed-in { font-size: 0.875rem !important; line-height: 1.45; color: #4F6273; margin-bottom: 0.25rem; }
</style>
""", unsafe_allow_html=True)

# === Sign-in gate: nothing below runs for users who are not allowlisted ===
user_email = require_login()

FIRST_YEAR = 2021
current_year = datetime.now().year


def years_label(years):
    return str(years[0]) if len(years) == 1 else f"{years[0]} to {years[-1]}"


# === Sidebar: what to fetch ===
with st.sidebar:
    st.subheader("Approval years")
    mode = st.segmented_control("Approval years", ["One year", "Range"], default="One year",
                                key="mode", label_visibility="collapsed") or "One year"
    if mode == "One year":
        year = st.selectbox("Year", list(range(current_year, FIRST_YEAR - 1, -1)))
        years = [int(year)]
    else:
        start, end = st.slider("Years", FIRST_YEAR, current_year, (FIRST_YEAR, current_year))
        years = list(range(start, end + 1))
    fetch = st.button("Fetch patents", type="primary", width="stretch")
    st.caption("A year's first fetch takes several minutes. Later fetches reuse saved lookups and run faster.")

    st.divider()
    # Plain HTML so the address isn't turned into a mailto link
    name, _, domain = user_email.partition("@")  # allow a line break after the @ only
    st.markdown(f'<p class="ob-signed-in">Signed in as<br>{name}@<wbr>{domain}</p>', unsafe_allow_html=True)
    st.button("Sign out", on_click=logout, width="stretch")

# The header is drawn after any fetch below, so it describes the data on screen
header = st.container()


# === Fetch ===
def run_fetch(years):
    for key in ("patent_df", "not_in_orange_book", "no_patents_listed", "fetched_years"):
        st.session_state.pop(key, None)
    label = years_label(years)
    log(f"Fetch started by {user_email}: years {years}")
    with st.status(f"Fetching {label}", expanded=True) as status:
        bar = st.progress(0.0)
        note = st.empty()
        dfs, not_in_ob, no_patents = [], [], []
        try:
            for n, yr in enumerate(years):
                note.write(f"{yr}: reading the FDA approvals list and the Orange Book")

                def progress(i, total, patent, n=n, yr=yr):
                    bar.progress(min(1.0, (n + i / total) / len(years)))
                    note.write(f"{yr}: reading patent {i} of {total} (US{patent})")

                df_year = generate_merged_df(yr, progress=progress)
                not_in_ob += [f"{name} ({yr})" for name in df_year.attrs.get("not_in_orange_book", [])]
                no_patents += [f"{name} ({yr})" for name in df_year.attrs.get("no_patents_listed", [])]
                df_year["Approval_Year"] = yr
                dfs.append(df_year)
        except Exception as e:
            log(f"Fetch failed: {e!r}")
            status.update(label=f"Couldn't fetch {yr}", state="error", expanded=True)
            note.error(f"{e}. Try again; if it fails again, check the app logs under Manage app.")
            return
        df = pd.concat(dfs, ignore_index=True)
        df.attrs = {}
        st.session_state.update({
            "patent_df": df, "not_in_orange_book": not_in_ob, "no_patents_listed": no_patents,
            "fetched_years": years, "editor_version": st.session_state.get("editor_version", 0) + 1,
        })
        log(f"Fetch finished: {len(df)} rows")
        status.update(label=f"Fetched {label}: {df['Patent Number'].nunique()} patents", state="complete",
                      expanded=False)


if fetch:
    run_fetch(years)

df = st.session_state.get("patent_df")
fetched = st.session_state.get("fetched_years") or []
not_in_ob = st.session_state.get("not_in_orange_book", [])
no_patents = st.session_state.get("no_patents_listed", [])

# === Header ===
with header:
    if df is not None and fetched:
        approvals = df.get("Drug Name", pd.Series(dtype=str)).nunique() + len(not_in_ob) + len(no_patents)
        lede = (f"Showing <strong>{years_label(fetched)}</strong>: {approvals} novel drug approvals "
                f"and {df['Patent Number'].nunique()} Orange Book-listed patents.")
    else:
        lede = "Solid-form patents listed in the Orange Book for FDA novel drug approvals."
    st.markdown(f'<div class="ob-title">Orange Bookinator</div><div class="ob-rule"></div>'
                f'<p class="ob-lede">{lede}</p>', unsafe_allow_html=True)
    st.write("")

if df is None:
    st.markdown("No data loaded yet. Choose one approval year or a range in the sidebar, "
                "then select **Fetch patents**.")
    st.stop()

# Bring tables fetched by earlier versions of the app up to date
for col, default in (("Drug Name", ""), ("Active Ingredient", ""), ("Approval Date", ""), ("Issue Date", ""),
                     ("Expiration Date", ""), ("PED Expiration", ""), ("DS", False), ("DP", False),
                     ("Lookup Status", "OK"), ("Form Evidence", ""), ("NDA Holder", ""), ("Assignee", ""),
                     ("SF", None), ("Crystalline", None), ("Amorphous", None), ("Salt", None), ("Cocrystal", None),
                     ("No XRPD", None), ("No Data", None), ("Crystalline Claims", ""),
                     ("Approval_Year", fetched[0] if fetched else current_year)):
    if col not in df.columns:
        df[col] = default
df = df.drop(columns=["Claims"], errors="ignore")
if "Google Patents" not in df.columns:
    df["Google Patents"] = "https://patents.google.com/patent/US" + df["Patent Number"].astype(str) + "/en"
st.session_state["patent_df"] = df

# === Summary figures ===
try:
    render_kpis(df, not_in_ob, no_patents)
except Exception as e:  # summary figures should never block the table
    st.warning(f"Summary figures unavailable: {e}")
st.write("")

excluded = len(not_in_ob) + len(no_patents)
tab_overview, tab_patents, tab_excluded = st.tabs(["Overview", "Patents", f"Not included ({excluded})"])

# === Overview charts (built from the full table, including review edits) ===
with tab_overview:
    try:
        render_charts(df, fetched)
    except Exception as e:  # a chart problem should never hide the table
        st.warning(f"Charts unavailable: {e}")

# === Patents table ===
FLAG_FILTERS = {"Any solid form": "SF", "Crystalline": "Crystalline", "Salt": "Salt", "Amorphous": "Amorphous",
                "Cocrystal": "Cocrystal", "Crystalline, no XRPD": "No XRPD", "Crystalline, no data": "No Data"}
FORM_FLAGS = ["Crystalline", "Amorphous", "Salt", "Cocrystal"]  # these set "Solid form"
EDITABLE = FORM_FLAGS + ["No XRPD", "No Data"]
COLUMN_ORDER = ["Drug Name", "Patent Number", "SF", "Crystalline", "Amorphous", "Salt", "Cocrystal", "No XRPD",
                "No Data", "Form Evidence", "Crystalline Claims",
                "Issue Date", "Expiration Date", "PED Expiration", "DS", "DP", "Active Ingredient",
                "Approval Date", "NDA Holder", "Assignee", "Lookup Status", "Google Patents"]
DATE = "MMM D, YYYY"
COLUMN_CONFIG = {
    "Drug Name": st.column_config.TextColumn("Drug", pinned=True),
    "Patent Number": st.column_config.TextColumn("Patent", pinned=True),
    "SF": st.column_config.CheckboxColumn("Solid form", help="Set automatically: crystalline, amorphous, salt or cocrystal"),
    "Crystalline": st.column_config.CheckboxColumn("Crystalline", help="Editable"),
    "Amorphous": st.column_config.CheckboxColumn("Amorphous", help="Editable"),
    "Salt": st.column_config.CheckboxColumn("Salt", help="Editable. Flagged only when the claims name a specific salt"),
    "Cocrystal": st.column_config.CheckboxColumn("Cocrystal", help="Editable. A cocrystal also counts as crystalline"),
    "No XRPD": st.column_config.CheckboxColumn(
        "No XRPD", help="Editable. A claim recites a crystalline form, and neither it nor any claim it depends on "
                        "recites X-ray diffraction data (peaks, 2θ, XRPD, unit cell). It may recite DSC, IR, "
                        "Raman or NMR data."),
    "No Data": st.column_config.CheckboxColumn(
        "No data", help="Editable. A claim recites a crystalline form, and neither it nor any claim it depends on "
                        "recites any characterizing data: no X-ray, spectroscopic or thermal data."),
    "Form Evidence": st.column_config.TextColumn("Evidence", width="large",
                                                 help="Claim phrases that set each flag"),
    "Crystalline Claims": st.column_config.TextColumn(
        "Crystalline claims", width="large",
        help="Claims reciting a crystalline form, grouped by the strongest data each recites or inherits: "
             "no data, thermal only (DSC, melting point), other data (IR, Raman, NMR, an unnamed figure) or XRPD"),
    "Issue Date": st.column_config.DateColumn("Issued", format=DATE),
    "Expiration Date": st.column_config.DateColumn("Expires", format=DATE),
    "PED Expiration": st.column_config.DateColumn("Expires with PED", format=DATE,
                                                  help="Expiration including pediatric exclusivity"),
    "DS": st.column_config.CheckboxColumn("DS", help="Drug substance patent"),
    "DP": st.column_config.CheckboxColumn("DP", help="Drug product patent"),
    "Active Ingredient": st.column_config.TextColumn("Active ingredient"),
    "Approval Date": st.column_config.DateColumn("FDA approval", format=DATE),
    "NDA Holder": st.column_config.TextColumn("NDA holder"),
    "Assignee": st.column_config.TextColumn("Assignee"),
    "Lookup Status": st.column_config.TextColumn("Lookup"),
    "Google Patents": st.column_config.LinkColumn("Google Patents", display_text="Open"),
}


def table_view(frame):
    """Display copy: real dates so columns sort by date, not alphabetically."""
    view = frame.copy()
    view["Approval Date"] = pd.to_datetime(view["Approval Date"], format="mixed", errors="coerce")
    view["Issue Date"] = pd.to_datetime(view["Issue Date"], errors="coerce")
    for col in ("Expiration Date", "PED Expiration"):
        view[col] = pd.to_datetime(view[col], format="%b %d, %Y", errors="coerce")
    return view


with tab_patents:
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    chosen = c1.pills("Show only patents flagged", list(FLAG_FILTERS), selection_mode="multi", key="flag_filter")
    search = c2.text_input("Search", placeholder="Drug, ingredient or patent number", key="table_search")

    filtered = df
    for name in chosen or []:
        filtered = filtered[filtered[FLAG_FILTERS[name]].fillna(False).astype(bool)]
    if search:
        term = search.strip().lower()
        hay = (filtered["Drug Name"].astype(str) + " " + filtered["Active Ingredient"].astype(str) + " "
               + filtered["Patent Number"].astype(str)).str.lower()
        filtered = filtered[hay.str.contains(term, regex=False)]

    failed = df.loc[df["Lookup Status"] != "OK", "Patent Number"].nunique()
    note = f"{len(filtered)} of {len(df)} rows."
    if failed:
        note += (f" {failed} patent(s) couldn't be read from Google Patents, so their flags are blank, "
                 "not negative; see the Lookup column.")
    st.caption(note)

    view = table_view(filtered)
    version = st.session_state.get("editor_version", 0)
    edited = st.data_editor(
        view,
        num_rows="fixed",
        width="stretch",
        height=min(640, 38 + 35 * max(len(view), 3)),
        hide_index=True,
        column_order=[c for c in COLUMN_ORDER if c in view.columns],
        column_config=COLUMN_CONFIG,
        disabled=[c for c in view.columns if c not in EDITABLE],
        key=f"editable_table_{version}",
    )

    # Save edits back to the full table by row, then redraw the editor from the saved data
    changed_rows = set()
    for col in EDITABLE:
        before, after = view[col], edited[col]
        same = before.eq(after).fillna(False) | (before.isna() & after.isna())
        rows = edited.index[~same]
        if len(rows):
            df.loc[rows, col] = after.loc[rows]
            changed_rows.update(rows)
    if changed_rows:
        rows = list(changed_rows)
        df.loc[rows, "SF"] = df.loc[rows, FORM_FLAGS].fillna(False).any(axis=1)
        st.session_state["patent_df"] = df
        st.session_state["editor_version"] = version + 1
        st.rerun()

    # Build the workbook in memory so simultaneous users never share a file on disk
    excel_buffer = io.BytesIO()
    with pd.ExcelWriter(excel_buffer, engine="xlsxwriter") as writer:
        edited[[c for c in COLUMN_ORDER if c in edited.columns]].to_excel(writer, index=False,
                                                                         sheet_name="Patent Data")
    suffix = (f"{fetched[0]}_{fetched[-1]}" if len(fetched) > 1 else str(fetched[0])) if fetched else "export"
    st.download_button("Download table (Excel)", data=excel_buffer.getvalue(),
                       file_name=f"Patent_Data_{suffix}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# === Approvals not in the table ===
with tab_excluded:
    if not excluded:
        st.markdown("Every approval in this period has patents listed in the Orange Book.")
    if not_in_ob:
        st.markdown("**Not in the Orange Book.** Usually biologics, which the Orange Book does not list.")
        st.markdown(", ".join(not_in_ob))
    if no_patents:
        st.markdown("**In the Orange Book with no listed patents.**")
        st.markdown(", ".join(no_patents))

st.divider()
st.caption(f"© {current_year} Barash Law LLC. Internal use only.")
