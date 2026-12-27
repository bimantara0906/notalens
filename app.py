import streamlit as st

st.set_page_config(page_title="NotaLens", page_icon="🧾")
st.title("NotaLens")

tab_input, tab_history, tab_reports = st.tabs(["Input", "Riwayat", "Laporan"])

with tab_input:
    st.info("Segera hadir")

with tab_history:
    st.info("Segera hadir")

with tab_reports:
    st.info("Segera hadir")
