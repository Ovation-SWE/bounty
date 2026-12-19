"""Accessibility checks on the web app's files that need no browser.

They guard what's easy to lose in an edit: names on icon-only buttons and dialogs, the live region, the landmarks,
focus rings, reduced motion, 44px touch targets, and the colour contrast of the theme tokens (WCAG AA) in both
themes. A browser pass (axe-core, keyboard walk-through) is still the real test; see README "Accessibility".
"""

import re
from html.parser import HTMLParser
from pathlib import Path

STATIC = Path(__file__).parent.parent / "src" / "bounty" / "static"
CSS = (STATIC / "style.css").read_text()
MODULES = sorted(p for p in STATIC.rglob("*.js") if p.name != "sw.js")


# --- index.html ---------------------------------------------------------------------------------------------


class Page(HTMLParser):
    """Collects each element's attributes and text, enough to ask "does this control have a name?"."""

    def __init__(self):
        super().__init__()
        self.els, self.stack = [], []

    def handle_starttag(self, tag, attrs):
        el = {"tag": tag, "attrs": dict(attrs), "text": "", "parents": [e["tag"] for e in self.stack]}
        self.els.append(el)
        if tag not in ("input", "meta", "link", "br", "img"):
            self.stack.append(el)

    def handle_endtag(self, tag):
        while self.stack:
            if self.stack.pop()["tag"] == tag:
                break

    def handle_data(self, data):
        for el in self.stack:
            el["text"] += data


def page(name="index.html"):
    p = Page()
    p.feed((STATIC / name).read_text())
    return p.els


def test_page_has_a_language_and_a_skip_link():
    els = page()
    assert els[0]["tag"] == "html" and els[0]["attrs"].get("lang")
    assert any(e["tag"] == "a" and e["attrs"].get("href") == "#view" and "skip" in e["attrs"].get("class", "") for e in els)


def test_every_control_in_the_page_has_a_name():
    """Buttons and links have text or an aria-label (icon-only ones get their icon from app.js)."""
    for e in page() + page("offer.html"):
        if e["tag"] in ("button", "a", "select"):
            assert e["text"].strip() or e["attrs"].get("aria-label"), f"<{e['tag']} id={e['attrs'].get('id')}> has no name"
        if e["tag"] in ("input", "textarea") and e["attrs"].get("type") != "hidden":
            assert "label" in e["parents"] or e["attrs"].get("aria-label"), f"<{e['tag']} name={e['attrs'].get('name')}> has no label"


def test_navigation_landmarks_are_labelled():
    navs = {e["attrs"].get("id"): e["attrs"] for e in page() if e["tag"] == "nav"}
    assert navs["tabbar"].get("aria-label") and navs["sideNav"].get("aria-label")
    asides = [e["attrs"] for e in page() if e["tag"] == "aside"]
    assert all(a.get("aria-label") for a in asides)


def test_one_polite_live_region_for_messages():
    live = [e["attrs"] for e in page() if e["attrs"].get("id") == "live"]
    assert live and live[0].get("role") == "status" and live[0].get("aria-live") == "polite"
    assert "sr-only" in live[0].get("class", "")
    ui = (STATIC / "lib" / "ui.js").read_text()
    assert "announce(" in ui.split("export function toast")[1], "toast() should read its message out through #live"


# --- the modules --------------------------------------------------------------------------------------------

ICON_ONLY = re.compile(r'h\("button", (\{(?:[^{}]|\{[^{}]*\})*\}), icon\("[a-z]+"(?:, "[^"]*")?\)\)')


def test_icon_only_buttons_have_an_aria_label():
    found = 0
    for p in MODULES:
        for m in ICON_ONLY.finditer(p.read_text()):
            found += 1
            assert "aria-label" in m.group(1), f"{p.relative_to(STATIC)}: {m.group(0)[:90]}"
    assert found >= 5  # the pattern still matches how buttons are written


def test_dialogs_are_named_and_shown_through_the_helper():
    """Every <dialog> has a name, and opens with ui.showModal (which puts focus back when it closes)."""
    for p in MODULES:
        text = p.read_text()
        for m in re.finditer(r'h\("dialog", (\{[^}]*\})', text):
            assert "aria-label" in m.group(1), f"{p.relative_to(STATIC)}: dialog without a name"
        if p.name != "ui.js":
            assert ".showModal()" not in text, f"{p.relative_to(STATIC)}: use showModal(dlg) from lib/ui.js"


def test_task_checkbox_is_named_after_its_task():
    row = (STATIC / "components" / "taskRow.js").read_text()
    assert re.search(r'"aria-label": \(checkable \? `Finish \$\{t\.title\}`', row)


def test_no_aria_selected_outside_options_and_tabs():
    """aria-selected only means something on option/tab/row/gridcell roles (a selected task row says so in text)."""
    for p in MODULES:
        for line in p.read_text().splitlines():
            if line.strip().startswith("//"):
                continue
            if "aria-selected" in line and not re.search(r'role: "(option|tab|row|gridcell)"', line):
                raise AssertionError(f"{p.relative_to(STATIC)}: {line.strip()[:100]}")


# --- style.css ----------------------------------------------------------------------------------------------


def test_focus_is_always_visible():
    assert re.search(r":focus-visible\s*\{[^}]*outline:\s*2px solid var\(--tui-tertiary\)", CSS)
    # anything that removes the outline must give focus another way (its wrapper's :focus-within)
    for m in re.finditer(r"([^{}]+)\{[^}]*outline:\s*(none|0)\b", CSS):
        sel = m.group(1).strip().split("\n")[-1]
        if sel.startswith(".view"):
            continue  # the view itself takes focus only so Tab can carry on from it
        wrapper = sel.split()[0]
        assert re.search(re.escape(wrapper) + r":focus-within", CSS), f"{sel} hides its focus ring"


def test_reduced_motion_turns_off_animation_and_transitions():
    block = CSS.split("@media (prefers-reduced-motion: reduce)")[1].split("}\n}")[0]
    assert "animation: none" in block and "transition: none" in block


def test_touch_targets_are_44px():
    assert re.search(r"--tap:\s*44px", CSS)
    coarse = CSS.split("@media (pointer: coarse)")[1].split("}\n}")[0]
    for sel in ("button.small", ".chip", ".seg button", ".later-menu button", ".bulk-bar button", ".button-link",
                ".small-select", ".query-form input", ".cal-num"):
        assert sel in coarse, f"{sel} isn't 44px on touch screens"
    # Rules of equal weight that come later win, so the touch sizes must be the last thing in the file: a compact
    # min-height written after them would shrink the control again on a phone.
    assert CSS.count("@media (pointer: coarse)") == 1, "keep every touch size in the one block at the end"
    assert CSS.rstrip().endswith(CSS.split("@media (pointer: coarse)")[1].rstrip()), "the touch block isn't last"


def tokens(selector_start):
    block = CSS.split(selector_start, 1)[1].split("}", 1)[0]
    return dict(re.findall(r"--tui-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", block))


def contrast(a, b):
    def lum(h):
        r, g, b_ = (int(h[i : i + 2], 16) / 255 for i in (1, 3, 5))
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b_)

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_colours_meet_aa_in_both_themes():
    """Catppuccin Mocha (default) and Latte (light, by the device or the theme setting), as the --tui-* tokens."""
    dark = tokens(":root {")
    light = tokens(':root[data-theme="light"] {')
    assert light == tokens(':root:not([data-theme="dark"]) {'), "auto-light and chosen-light tokens differ"
    for name, t in (("mocha", dark), ("latte", light)):
        for text in ("on-surface", "on-surface-variant", "primary", "error", "success", "warning", "info", "tertiary"):
            for bg in ("background", "surface-container-low", "surface-container", "surface-hover"):
                c = contrast(t[text], t[bg])
                assert c >= 4.5, f"{name}: --tui-{text} on --tui-{bg} is {c:.2f}:1"
        assert contrast(t["on-primary"], t["primary"]) >= 4.5, f"{name}: primary button text"
        assert contrast(t["on-error"], t["error"]) >= 4.5, f"{name}: count badges"
        assert contrast(t["on-secondary-container"], t["secondary-container"]) >= 4.5, f"{name}: selected rows"
        assert contrast(t["tertiary"], t["background"]) >= 3, f"{name}: the focus ring"
        assert contrast(t["outline"], t["surface-container-lowest"]) >= 3, f"{name}: field borders"
