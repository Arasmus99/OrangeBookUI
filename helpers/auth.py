"""Simple email gate for the Orange Bookinator.

Users type their email; the app admits only addresses in ALLOWED_EMAILS.
There is no password or email verification, so this keeps out casual
visitors, not anyone who knows an allowed address. Keep the repo private
so the list is not visible.

To add or remove a user, edit ALLOWED_EMAILS and push.
"""

import streamlit as st

# Lowercase; matching ignores case and surrounding spaces
ALLOWED_EMAILS = {
    "jordan.russell@ebarashlaw.com", "eyal.barash@ebarashlaw.com",
}


def logout():
    st.session_state.pop("user_email", None)


def require_login():
    """Stop the script unless an allowed email has been entered.

    Returns the signed-in email when access is granted.
    """
    if st.session_state.get("user_email"):
        return st.session_state["user_email"]

    _, middle, _ = st.columns([1, 1.1, 1])
    with middle:
        st.write("")
        st.markdown('<div class="ob-title">Orange Bookinator</div><div class="ob-rule"></div>'
                    '<p class="ob-lede">Sign in with your Barash Law email address.</p>',
                    unsafe_allow_html=True)
        st.write("")
        with st.form("login"):
            email = st.text_input("Email", placeholder="name@ebarashlaw.com")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            email = email.strip().lower()
            if email in ALLOWED_EMAILS:
                st.session_state["user_email"] = email
                st.rerun()
            st.error("This email doesn't have access. Ask the app administrator to add it.")

    st.stop()
