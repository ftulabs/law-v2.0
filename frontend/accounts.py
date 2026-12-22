"""Accounts: who can sign in, and who may run analyses.

The rules are the service's (`backend/auth/service.py`): a role can only be one of the two that
exist, and the last administrator cannot be demoted. This screen asks for confirmation, shows
what changed, and passes on the reason when the service refuses.
"""
from __future__ import annotations

import html

import streamlit as st

from backend import auth

from . import shell, theme
from .researcher import when_text

CSS = """
  .st-key-ac_table [data-testid="stHorizontalBlock"]{border-bottom:1px solid var(--rule);
    align-items:center;padding:.35rem 0;}
  .st-key-ac_table p{margin:0;overflow-wrap:anywhere;}
  .st-key-ac_table p.hd{font-size:.88rem;color:var(--ink-soft);}
"""
CAN = {auth.ADMIN: "Run analyses, choose models, manage accounts",
       auth.RESEARCHER: "Read results, check quotes, download"}


def change(user_id: str, email: str, role: str, by) -> tuple[bool, str]:
    """Apply one role change on behalf of `by`. Returns (done, the sentence to show)."""
    if not auth.can_run(by):
        return False, "Only an administrator can change accounts."
    if user_id == by.user_id:
        return False, "You cannot change your own role. Ask another administrator."
    try:
        u = auth.set_role(email, role)
    except auth.AuthError as e:
        return False, str(e)
    word = "an administrator" if u.is_admin else "a researcher"
    return True, f"{u.display_name} is now {word}. It takes effect the next time they click anything."


@st.dialog("Change this account?")
def _confirm(target, role: str, by) -> None:
    what = ("They will be able to run analyses, choose models and manage accounts." if role == auth.ADMIN
            else "They will no longer be able to run analyses or manage accounts.")
    st.markdown(f"**{html.escape(target.display_name)}** ({html.escape(target.email)}). {what}")
    c = st.columns(2)
    if c[0].button("Make administrator" if role == auth.ADMIN else "Make researcher",
                   type="primary", key="ac_yes", width="stretch"):
        st.session_state["ac_note"] = change(target.user_id, target.email, role, by)
        st.rerun()
    if c[1].button("Cancel", key="ac_no", width="stretch"):
        st.rerun()


def render(user) -> None:
    if not auth.can_run(user):
        return
    theme.inject_style(CSS)
    shell.lead("People create their own account on the sign-in page and start as researchers.")
    note = st.session_state.pop("ac_note", None)
    if note:
        (st.success if note[0] else st.error)(note[1])
    people = sorted(auth.list_users(), key=lambda u: (not u.is_admin, u.display_name.lower()))
    if not people:
        st.markdown('<div class="vt-empty"><b>No accounts yet</b><p>Sign-in is turned off on this '
                    'server, or nobody has registered.</p></div>', unsafe_allow_html=True)
        return
    only_admin = sum(u.is_admin for u in people) <= 1
    widths = [1.3, 1.8, 1.9, 1.2, 1.3]
    with st.container(key="ac_table"):
        for col, text in zip(st.columns(widths), ("Name", "Email", "Can", "Last sign-in", "")):
            col.markdown(f'<p class="hd">{text}</p>', unsafe_allow_html=True)
        for u in people:
            c = st.columns(widths)
            word = "Administrator" if u.is_admin else "Researcher"
            c[0].markdown(f"<p class='ac'><b>{html.escape(u.display_name)}</b><br>{word}</p>",
                          unsafe_allow_html=True)
            c[1].markdown(f"<p class='ac'>{html.escape(u.email)}</p>", unsafe_allow_html=True)
            c[2].markdown(f'<p class="vt-small">{CAN[auth.ADMIN if u.is_admin else auth.RESEARCHER]}'
                          f'</p>', unsafe_allow_html=True)
            seen = str(u.last_login_at).replace(" ", "T") if u.last_login_at else None
            c[3].markdown(f'<p class="vt-small">{when_text(seen) if seen else "Never"}</p>',
                          unsafe_allow_html=True)
            if u.user_id == user.user_id:
                c[4].markdown('<p class="vt-small">You</p>', unsafe_allow_html=True)
            elif u.is_admin and only_admin:
                c[4].markdown('<p class="vt-small">The only administrator</p>',
                              unsafe_allow_html=True)
            elif c[4].button("Make researcher" if u.is_admin else "Make administrator",
                             key=f"ac_{u.user_id}", width="stretch"):
                _confirm(u, auth.RESEARCHER if u.is_admin else auth.ADMIN, user)


def first_admin_offer(user) -> None:
    """On a new installation nobody can run anything. Offer the role to the person signed in;
    once an administrator exists this is never drawn, and the service refuses the claim."""
    if auth.can_run(user) or auth.admin_count():
        return
    st.warning("**This installation has no administrator yet**, so nobody can run an analysis. "
               "If you are the person setting it up, take the role now.")
    if st.button("Make my account the administrator", key="ac_claim"):
        try:
            st.session_state["user"] = auth.claim_first_admin(user.user_id)
        except auth.AuthError as e:
            st.error(str(e))
        else:
            st.rerun()
