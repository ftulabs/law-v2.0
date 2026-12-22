"""The frame every screen sits in: page styles, the header, the static documents.

What used to be one 400-line stylesheet inside app.py is split in two. `theme.py` owns the
tokens and Streamlit's own widgets; this file owns the markup the app draws itself. A screen
with styles nobody else uses keeps them in its own module.
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from . import theme

_STATIC = Path(__file__).resolve().parent / "static"
_DOCS = Path(__file__).resolve().parent.parent / "docs"

CSS = """
  /* Elements that only carry a stylesheet or a hidden script still take a row and a gap in
     Streamlit's layout. Several of them stacked at the top were ~60px of empty page. */
  [data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] style:only-child),
  [data-testid="stElementContainer"]:has(> iframe[height="0"]),
  [data-testid="stElementContainer"]:has(> [data-testid="stIFrame"][height="0"]),
  [data-testid="stElementContainer"]:has(> [data-testid="stHtml"] .vt-mark:only-child){
    position:absolute !important;height:0 !important;overflow:hidden;}

  /* Streamlit pulls every markdown block up by a rem, which laid rows over their own rules. */
  [data-testid="stMarkdownContainer"]:has(> .vt-title, > .vt-brandline, > .vt-h2, > .vt-small,
    > .vt-lead, > .vt-kv, > .ec, > .hd, > .ac){margin-bottom:0 !important;}
  .vt-title{font-size:1.55rem;font-weight:700;letter-spacing:-.02em;line-height:1.25;
    margin:0;color:var(--ink);text-wrap:balance;}
  .vt-brandline{display:flex;align-items:center;gap:1.1rem;flex-wrap:wrap;}
  p.vt-lead{color:var(--ink-soft);font-size:.98rem;line-height:1.55;max-width:72ch;
    margin:0 0 .6rem;}
  .vt-h2{font-size:1.08rem;font-weight:600;color:var(--ink);margin:.9rem 0 .1rem;line-height:1.35;}
  p.vt-small{font-size:.9rem !important;color:var(--ink-soft);line-height:1.5;margin:0 !important;}
  .vt-kv{display:grid;grid-template-columns:auto 1fr;gap:.3rem 1.2rem;margin:.3rem 0 .5rem;
    font-size:.98rem;}
  .vt-kv dt{color:var(--ink-soft);font-weight:400;}
  .vt-kv dd{margin:0;font-weight:600;color:var(--ink);font-variant-numeric:tabular-nums;}
  .vt-empty{border:1px solid var(--rule);border-radius:12px;background:var(--panel);
    padding:1.2rem 1.4rem;max-width:72ch;}
  .vt-empty b{display:block;font-size:1.05rem;margin-bottom:.25rem;color:var(--ink);}
  .vt-empty p{margin:.15rem 0;color:var(--ink-soft);line-height:1.6;}
  .vt-rule{border:0;border-top:1px solid var(--rule);margin:.5rem 0;}

  /* left menu (administrator): narrow enough to leave the matrix its nine columns at 1440px */
  [data-testid="stSidebar"][aria-expanded="true"]{width:248px !important;min-width:248px !important;}
  [data-testid="stSidebarContent"]{padding-left:10px !important;padding-right:10px !important;}
  [data-testid="stSidebarNav"]{padding-left:0 !important;padding-right:0 !important;}

  /* A narrow window: the globe, the matrix and the law's text each take the full width, and what
     sat beside them goes underneath. Streamlit itself only stacks below 640px. */
  @media(max-width:1000px){
    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] iframe){flex-wrap:wrap;}
    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] iframe) > [data-testid="stColumn"]{
      min-width:100%;flex:1 1 100%;}
  }
  [data-testid="stSidebar"]{background:var(--paper-2);border-right:1px solid var(--rule);}
  [data-testid="stSidebarNavLink"]{min-height:40px;border-radius:8px;}
  [data-testid="stSidebarNavLink"] span{color:var(--ink) !important;font-size:.95rem;}
  [data-testid="stSidebarNavLink"][aria-current="page"]{background:var(--accent-soft) !important;}
  [data-testid="stSidebarNavLink"][aria-current="page"] span{color:var(--accent) !important;
    font-weight:600;}
  [data-testid="stNavSectionHeader"], [data-testid="stNavSectionHeader"] *{
    color:var(--ink-soft) !important;font-size:.82rem;font-weight:600;}

  /* A radio group drawn as a row of cards. It stays one native radio: arrow keys, a group
     label and a single stored value, so nothing can disagree about what is chosen. */
  [class*="st-key-cards_"] [data-testid="stElementContainer"],
  [class*="st-key-cards_"] [data-testid="stRadio"]{width:100% !important;}
  [class*="st-key-cards_"] [role="radiogroup"]{gap:.7rem;width:100%;align-items:stretch;}
  [class*="st-key-cards_"] [role="radiogroup"] > label{flex:1 1 200px;align-items:flex-start;
    border:1px solid var(--rule);border-radius:12px;background:var(--panel);margin:0;
    padding:.8rem 1rem .85rem;min-height:44px;cursor:pointer;transition:border-color .15s ease;}
  [class*="st-key-cards_col_"] [role="radiogroup"] > label{flex:0 0 auto;width:100%;}
  [class*="st-key-cards_"] [role="radiogroup"] > label:hover{border-color:var(--accent);}
  [class*="st-key-cards_"] [role="radiogroup"] > label:has(input:checked){
    border-color:var(--accent);box-shadow:0 0 0 2px var(--ring);}
  [class*="st-key-cards_"] [role="radiogroup"] > label:has(input:focus-visible){
    outline:3px solid var(--ring);outline-offset:2px;}
  [class*="st-key-cards_"] [role="radiogroup"] [data-testid="stCaptionContainer"],
  [class*="st-key-cards_"] [role="radiogroup"] [data-testid="stCaptionContainer"] *{
    color:var(--ink-soft) !important;font-size:.88rem;line-height:1.55;opacity:1 !important;}
  [class*="st-key-cards_"] [role="radiogroup"] [data-testid="stCaptionContainer"] strong{
    color:var(--ink) !important;}

  [data-testid="stProgress"] [role="progressbar"] > div{background:var(--paper-3) !important;}
  .stButton button:disabled{background:var(--paper-3) !important;border-color:var(--rule) !important;
    cursor:not-allowed;}
  .stButton button:disabled, .stButton button:disabled *{color:var(--ink-soft) !important;}

  /* the empty circle and box were drawn in the hairline colour, about 1.2:1 */
  [role="radiogroup"] label:not(:has(input:checked)) > div:first-child{background-color:var(--ink-faint) !important;}
  [data-testid="stCheckbox"] label:has(input[aria-checked="false"]) > span:first-child,
  [data-testid="stCheckbox"] label:not(:has(input:checked)) > span:first-child{border-color:var(--ink-faint) !important;}

  /* tabs, status words, quotes: used by the result screens */
  .stTabs [role="tablist"]{gap:1.4rem;border-bottom:1px solid var(--rule);}
  .stTabs [role="tab"]{font-size:.98rem;font-weight:600;color:var(--ink-soft);padding:.5rem 0;}
  .stTabs [aria-selected="true"]{color:var(--accent) !important;}
  .quote{color:var(--ink);border:1px solid var(--rule);background:var(--paper-2);
    padding:.7rem .9rem;margin:.5rem 0 .4rem;font-size:.92rem;line-height:1.6;border-radius:9px;
    overflow-wrap:anywhere;}
  .cite{font-family:var(--mono);font-size:.8rem;color:var(--ink-soft);}
  .law{font-weight:600;}
  .srcurl{font-family:var(--mono);font-size:.78rem;overflow-wrap:anywhere;}
  .verdict{display:flex;align-items:center;gap:.5rem;}
  .vbar{flex:1;height:8px;background:var(--paper-3);border-radius:99px;overflow:hidden;}
  .vbar > i{display:block;height:100%;background:var(--c);border-radius:99px;}
  .vnum{font-family:var(--mono);font-weight:600;font-size:.84rem;color:var(--c);}
  .vtag{font-size:.78rem;color:var(--ink-soft);}
  .bd{display:grid;grid-template-columns:150px 1fr 48px;align-items:center;gap:.6rem;margin:.35rem 0;}
  .bd .lab{font-size:.84rem;color:var(--ink-soft);}
  .bd .track{height:7px;background:var(--paper-3);border-radius:99px;overflow:hidden;}
  .bd .track > i{display:block;height:100%;background:var(--accent);border-radius:99px;}
  .bd .val{font-family:var(--mono);font-size:.8rem;text-align:right;}

  /* RDTII score: neutral grey, a different axis from confidence */
  .stamp{display:inline-flex;align-items:center;gap:.5rem;font-family:var(--mono);
    border:1px solid var(--rule);border-radius:9px;padding:.32rem .6rem;background:var(--paper-2);
    color:var(--ink);}
  .stamp .pie,.sc-tile .pie{width:15px;height:15px;border-radius:50%;flex:none;
    border:1.5px solid var(--ink-soft);
    background:conic-gradient(var(--ink-soft) var(--p,0%), transparent 0);}
  .stamp .sc-cap{font-size:.72rem;color:var(--ink-soft);display:block;}
  .stamp .sc-num{font-weight:600;font-size:1rem;line-height:1;}
  .stamp .sc-tier{font-size:.74rem;color:var(--ink-soft);}
  .stamp.mini{padding:.18rem .45rem;gap:.35rem;}
  .scorecard{display:flex;flex-wrap:wrap;gap:.6rem;margin:.2rem 0 .4rem;}
  .sc-tile{display:flex;flex-direction:column;gap:.3rem;border:1px solid var(--rule);
    background:var(--panel);padding:.6rem .85rem;border-radius:10px;min-width:112px;}
  .sc-tile .ind{font-size:.8rem;font-weight:600;color:var(--ink-soft);}
  .sc-tile .scrow{display:flex;align-items:center;gap:.4rem;}
  .sc-tile .scv{font-family:var(--mono);font-weight:700;font-size:1.3rem;line-height:1;}
  .sc-tile .meta{font-size:.78rem;color:var(--ink-soft);}

  /* how well scanned pages were read */
  .ocr-forensics{border:1px solid var(--rule);border-radius:12px;overflow:hidden;
    background:var(--panel);margin:.6rem 0 .2rem;}
  .ocr-head{display:flex;justify-content:space-between;align-items:center;gap:1rem;
    padding:.8rem 1.1rem;border-bottom:1px solid var(--rule-soft);background:var(--panel-2);}
  .ocr-headline{text-align:right;line-height:1.2;}
  .ocr-headline .hv{display:block;font-weight:700;font-size:1.15rem;color:var(--c);}
  .ocr-headline .hk{font-size:.8rem;color:var(--c);}
  .ocr-row{display:grid;grid-template-columns:1.5fr 1.3fr .9fr;gap:1.3rem;align-items:center;
    padding:.75rem 1.1rem;border-bottom:1px solid var(--rule-soft);}
  .ocr-row:last-child{border-bottom:none;}
  .ocr-doc .ttl{font-weight:600;line-height:1.3;}
  .ocr-doc .meta,.ocr-conf .cval{font-family:var(--mono);font-size:.78rem;color:var(--ink-soft);}
  .ocr-row .cap{font-size:.78rem;color:var(--ink-soft);margin-bottom:.28rem;}
  .ocr-conf .track{height:8px;background:var(--paper-3);border-radius:99px;overflow:hidden;}
  .ocr-conf .track > i{display:block;height:100%;background:var(--accent);border-radius:99px;}
  .ocr-verdict{text-align:right;}
  .ocr-cer{font-weight:700;font-size:1.4rem;line-height:1;color:var(--c);display:block;}
  .ocr-stamp{display:inline-block;margin-top:.34rem;font-size:.78rem;font-weight:600;
    padding:.14rem .55rem;border-radius:99px;border:1px solid currentColor;}
  .ocr-stamp.pass{color:var(--good);} .ocr-stamp.fail{color:var(--bad);}
  .ocr-stamp.none{color:var(--ink-soft);border-color:var(--rule);}

  /* explanations written as small tables of terms */
  .explain{font-size:.9rem;line-height:1.55;color:var(--ink);max-width:80ch;}
  .explain .thead{margin-bottom:.35rem;}
  .explain .row{display:flex;justify-content:space-between;gap:1rem;margin:.25rem 0;align-items:baseline;}
  .explain .k{color:var(--ink-soft);} .explain .k b{color:var(--ink);}
  .explain .w{font-family:var(--mono);font-weight:600;flex:none;}
  .explain .d{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.4rem;}
  .explain .frm{font-family:var(--mono);font-size:.8rem;color:var(--ink-soft);
    background:var(--paper-2);border-radius:7px;padding:.4rem .55rem;margin:.45rem 0;display:block;}
  .explain .note{color:var(--ink-soft);margin-top:.4rem;}

  [data-testid="stPopover"]{display:flex;justify-content:flex-end;}
  [data-testid="stPopover"] button{background:var(--panel) !important;
    border:1px solid var(--rule) !important;color:var(--ink) !important;border-radius:9px;}
  [data-testid="stPopover"] button:hover{color:var(--accent) !important;
    border-color:var(--accent) !important;}
"""

#: Half the wordmark is navy, which disappears on the dark ground. Swapping light for dark while
#: keeping the hue makes the navy pale blue and leaves the rest recognisably the same mark.
_LOGO_DARK = (' img.vt-logo,[data-testid="stSidebarLogo"],[data-testid="stHeaderLogo"],'
              '[data-testid="stLogo"]{filter:invert(1) hue-rotate(180deg);}')


def sync_static(filename: str) -> bool:
    """docs/<file> → frontend/static/, where Streamlit's file server exposes it at
    /app/static/<file>. docs/ stays the single source; these copies are generated."""
    src = _DOCS / filename
    if not src.exists():
        return False
    try:
        _STATIC.mkdir(exist_ok=True)
        dst = _STATIC / filename
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
            dst.write_bytes(src.read_bytes())
        return True
    except OSError:
        return False


def inject() -> None:
    theme.inject_style(CSS + (_LOGO_DARK if theme.is_dark() else ""))


def header(title: str, user, *, brand: bool = False) -> None:
    """One row: what this screen is, and the account menu. `brand` puts the wordmark in it
    for the role that has no left menu to carry it."""
    from . import auth_ui                                         # noqa: PLC0415
    left, right = st.columns([5, 1.25], vertical_alignment="center")
    with left:
        mark = theme.wordmark_html(30) if brand else ""
        head = (f'<div class="vt-title" role="heading" aria-level="1">{title}</div>'
                if title else "")
        st.markdown(f'<div class="vt-brandline">{mark}{head}</div>', unsafe_allow_html=True)
    with right:
        auth_ui.account_control(user)


def heading(text: str) -> None:
    # role=heading rather than <h2>: Streamlit bolts a permalink icon onto markdown headings.
    st.markdown(f'<div class="vt-h2" role="heading" aria-level="2">{text}</div>',
                unsafe_allow_html=True)


def lead(text: str) -> None:
    st.markdown(f'<p class="vt-lead">{text}</p>', unsafe_allow_html=True)


def reach_notice(reach, admin: bool) -> None:
    """Above anything a run shows when it did not read enough law (`backend/run_reach.py`)."""
    if reach.state == "not_run":
        st.error(f"**This analysis has no result.** {reach.reason} It does not mean the country "
                 "has no such law. Run it again when the portal answers.",
                 icon=":material/error:")
    elif reach.state == "incomplete":
        st.warning(f"**Part of the law is missing from this analysis.** {reach.reason} The rows "
                   "below are quoted from laws that were read. An indicator marked \u201cNot assessed\u201d "
                   "is unknown, not absent. "
                   + ("Run it again when the portal answers." if admin else
                      "Ask your administrator to run it again."), icon=":material/warning:")


def to_top() -> None:
    """Scroll the page to its top. Moving to the next row keeps the browser where the Save
    button was, which is below the row the reviewer now has to read."""
    import streamlit.components.v1 as components                  # noqa: PLC0415
    components.html("<script>(function(){var m=window.parent.document.querySelector("
                    "'[data-testid=\"stMain\"]');if(m)m.scrollTo(0,0);})();</script>", height=0)
