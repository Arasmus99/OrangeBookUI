import io
import streamlit as st
import pandas as pd
from helpers.auth import require_login, logout
from helpers.generate_merged_df import generate_merged_df, FLAG_COLUMNS
from helpers.formatting import format_claims
from helpers.charts import render_overview
from datetime import datetime

st.set_page_config(page_title="Novel Drug Search", layout="wide", initial_sidebar_state="expanded")

# === Sign-in gate: nothing below runs for users who are not allowlisted ===
user_email = require_login()

# === Firm Logo ===
st.sidebar.image("firm_logo.png", width='stretch')
st.sidebar.caption(f"Signed in as **{user_email}**")
st.sidebar.button("Sign out", on_click=logout)
st.sidebar.markdown("---")

# === Mode Selection ===
mode = st.sidebar.radio("Select Data Mode:", ["Single Year", "Range"], horizontal=True)

# Future years cannot be included
current_year = datetime.now().year

if mode == "Single Year":
    year = st.sidebar.number_input("Enter FDA Approval Year", min_value=2021, max_value=current_year, value=current_year)
    years = [int(year)]
else:
    year_range = st.sidebar.slider("Select FDA Approval Year Range", min_value=2021, max_value=current_year, value=(2021, current_year))
    years = list(range(year_range[0], year_range[1] + 1))

# === Fetch Button ===
if st.sidebar.button("Fetch and Analyze Patents"):
    with st.spinner("Fetching and analyzing data. This may take several minutes..."):
        try:
            for key in ("patent_df", "not_in_orange_book", "no_patents_listed", "fetched_years"):
                st.session_state.pop(key, None)

            status = st.sidebar.empty()
            dfs, not_in_ob, no_patents = [], [], []
            for yr in years:
                status.write(f"Scraping data for **{yr}**...")

                def progress(i, total, patent, yr=yr):
                    status.write(f"**{yr}**: reading patent {i} of {total} (US{patent})")

                df_year = generate_merged_df(yr, progress=progress)
                not_in_ob += [f"{name} ({yr})" for name in df_year.attrs.get("not_in_orange_book", [])]
                no_patents += [f"{name} ({yr})" for name in df_year.attrs.get("no_patents_listed", [])]
                df_year["Approval_Year"] = yr
                dfs.append(df_year)
            status.empty()

            df = pd.concat(dfs, ignore_index=True)
            df.attrs = {}
            st.session_state["patent_df"] = df
            st.session_state["not_in_orange_book"] = not_in_ob
            st.session_state["no_patents_listed"] = no_patents
            st.session_state["fetched_years"] = years
            st.session_state["editor_version"] = st.session_state.get("editor_version", 0) + 1
            st.success("✅ Data fetched and analyzed successfully.")
        except Exception as e:
            st.error(f"Data fetch failed: {e}")

# === Filters Header ===
st.sidebar.markdown("### Filter Results By")
show_sf = st.sidebar.checkbox("Show Any Solid Form (SF)", value=False)
show_crystalline = st.sidebar.checkbox("Show Crystalline", value=False)
show_salt = st.sidebar.checkbox("Show Salt", value=False)
show_amorphous = st.sidebar.checkbox("Show Amorphous", value=False)

# === Main Title ===
st.title("🔬 The Orange Bookinator")
st.caption("Automated extraction and analysis of novel drugs with therapeutic equivalence patent claims.")

if "patent_df" in st.session_state and st.session_state["patent_df"] is not None:
    df = st.session_state["patent_df"]
    for col, default in (("Lookup Status", "OK"), ("Form Evidence", ""), ("Claims", ""), ("Issue Date", ""), ("SF", None),
                         ("Crystalline", None), ("Amorphous", None), ("Salt", None)):
        if col not in df.columns:
            df[col] = default
    filtered_df = df.copy()

    for show, col in ((show_sf, "SF"), (show_crystalline, "Crystalline"), (show_salt, "Salt"), (show_amorphous, "Amorphous")):
        if show:
            filtered_df = filtered_df[filtered_df[col].fillna(False).astype(bool)]

    # === Lookup problems and drugs that could not be included ===
    failed = df[df["Lookup Status"] != "OK"]
    if not failed.empty:
        st.warning(
            f"{failed['Patent Number'].nunique()} patent(s) could not be read from Google Patents; "
            "their solid-form flags are blank, not negative. See the Lookup Status column."
        )
    not_in_ob = st.session_state.get("not_in_orange_book", [])
    no_patents = st.session_state.get("no_patents_listed", [])
    if not_in_ob or no_patents:
        with st.expander(f"Approvals not in the table ({len(not_in_ob) + len(no_patents)})"):
            if not_in_ob:
                st.markdown("**Not in the Orange Book** (usually biologics, which the Orange Book does not list):")
                st.write(", ".join(not_in_ob))
            if no_patents:
                st.markdown("**In the Orange Book with no listed patents:**")
                st.write(", ".join(no_patents))

    # === Overview charts (built from the full table, including review edits) ===
    st.subheader("📊 Overview")
    try:
        render_overview(df, not_in_ob, no_patents, st.session_state.get("fetched_years"))
    except Exception as e:  # a chart problem should never hide the table below
        st.warning(f"Charts unavailable: {e}")

    # === Editable Table ===
    # Only the solid-form flags are editable. SF updates automatically from the other three.
    st.subheader("📋 Editable Patent Data Table")
    view = filtered_df.drop(columns=["Claims"], errors='ignore')
    editable = ["Crystalline", "Amorphous", "Salt"]
    version = st.session_state.get("editor_version", 0)
    edited_df = st.data_editor(
        view,
        num_rows="fixed",
        width='stretch',
        disabled=[c for c in view.columns if c not in editable],
        key=f"editable_table_{version}",
    )

    # Save edits back to the full table by row, then redraw the editor from the saved data
    changed_rows = set()
    for col in editable:
        before, after = view[col], edited_df[col]
        same = before.eq(after).fillna(False) | (before.isna() & after.isna())
        rows = edited_df.index[~same]
        if len(rows):
            df.loc[rows, col] = after.loc[rows]
            changed_rows.update(rows)
    if changed_rows:
        rows = list(changed_rows)
        df.loc[rows, "SF"] = df.loc[rows, editable].fillna(False).any(axis=1)
        st.session_state["patent_df"] = df
        st.session_state["editor_version"] = version + 1
        st.rerun()

    # === Download Button ===
    if mode == "Single Year":
        filename = f"Patent_Data_{year}.xlsx"
    else:
        filename = f"Patent_Data_{year_range[0]}_{year_range[1]}.xlsx"

    # Build the workbook in memory so simultaneous users never share a file on disk
    excel_buffer = io.BytesIO()
    with pd.ExcelWriter(excel_buffer, engine="xlsxwriter") as writer:
        edited_df.to_excel(writer, index=False, sheet_name="Patent Data")

    st.download_button(
        label="📥 Download Table as Excel",
        data=excel_buffer.getvalue(),
        file_name=filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    # === View Claims ===
    st.subheader("📑 View Patent Claims")
    selected_patent = st.selectbox("Select Patent Number to View Claims:", edited_df["Patent Number"].dropna().unique())
    selected_row = df[df["Patent Number"] == selected_patent]
    if not selected_row.empty:
        row = selected_row.iloc[0]
        if row["Lookup Status"] != "OK":
            st.warning(f"US{selected_patent}: {row['Lookup Status']}")
        if row["Form Evidence"]:
            st.markdown(f"**Form evidence:** {row['Form Evidence']}")
        formatted_claims = format_claims(row["Claims"])
        st.markdown("#### Patent Claims")
        st.text_area(
            label="Claims (formatted for review and copy-paste):",
            value=formatted_claims,
            height=700,
            key=f"claims_text_area_{selected_patent}"
        )
else:
    st.info("Use the sidebar to fetch and analyze patent data for the selected year or year range.")

st.markdown("---")
st.caption("© 2025 Barash Law LLC | Internal Use Only")
