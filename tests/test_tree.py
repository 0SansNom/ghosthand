from ghosthand.tree import KEYBOARD, add_screen_text, flatten, render


def frame(x, y, w, h):
    return {"x": x, "y": y, "width": w, "height": h}


SETTINGS = {
    "type": "Application",
    "frame": frame(0, 0, 402, 874),
    "label": "Réglages",
    "children": [
        {"type": "StaticText", "label": "Réglages", "frame": frame(20, 120, 140, 40)},
        {
            # Textless cell wrapping a labeled button: only the button should remain.
            "type": "Cell",
            "frame": frame(16, 430, 370, 52),
            "children": [
                {
                    "type": "Button",
                    "label": "Général",
                    "identifier": "com.apple.settings.general",
                    "frame": frame(16, 430, 370, 52),
                    "children": [{"type": "StaticText", "label": "Général", "frame": frame(60, 440, 80, 30)}],
                }
            ],
        },
        {"type": "TextField", "placeholder": "Rechercher", "frame": frame(16, 200, 370, 36), "focused": True},
        {"type": "Button", "label": "Off screen", "frame": frame(16, 2000, 370, 52)},
        {"type": "Button", "label": "Hidden", "frame": frame(16, 300, 0, 0)},
        {"type": "Toolbar", "label": "Barre d’outils", "frame": frame(0, 0, 402, 874)},
        {"type": "Other", "label": "Compte\u00a0Apple", "frame": frame(0, 500, 100, 20)},
        # Exact duplicate (e.g. twin scroll bars) is listed once.
        {"type": "Other", "label": "Compte\u00a0Apple", "frame": frame(0, 500, 100, 20)},
        {"type": "Cell", "label": "safari", "frame": frame(0, 600, 402, 50),
         "children": [{"type": "Other", "label": "safari", "frame": frame(0, 600, 402, 50)}]},
    ],
}


def test_flatten_keeps_meaningful_visible_elements_in_order():
    elements = flatten(SETTINGS, 402, 874)
    assert [(e.index, e.type, e.label) for e in elements] == [
        (0, "StaticText", "Réglages"),
        (1, "Button", "Général"),
        (2, "TextField", ""),
        (3, "Other", "Compte Apple"),
        (4, "Cell", "safari"),
    ]


def test_center_and_render():
    general = flatten(SETTINGS, 402, 874)[1]
    assert general.center == (201, 456)
    text = render(flatten(SETTINGS, 402, 874))
    assert '[1] Button "Général" id=com.apple.settings.general @(201,456)' in text
    assert '[2] TextField placeholder="Rechercher" (focused) @(201,218)' in text


def test_render_empty_screen():
    assert render([]) == "(no visible elements)"


def test_focused_flag_only_on_text_inputs():
    web = {"type": "Link", "label": "Apple", "frame": frame(0, 0, 50, 20), "focused": True}
    (link,) = flatten(web, 402, 874)
    assert "focused" not in link.describe()



PIP_OVER_SETTINGS = {
    "type": "Application", "bundleId": "com.apple.Preferences", "frame": frame(0, 0, 440, 956),
    "children": [
        {"type": "Window", "frame": frame(0, 0, 440, 956), "children": [
            {"type": "Button", "label": "Précédent", "identifier": "BackButton", "frame": frame(20, 70, 44, 30)},
            {"type": "Button", "label": "Général", "frame": frame(0, 400, 440, 50)},
        ]},
        # Added by the runner: a Picture in Picture video over the top of the screen.
        {"type": "Window", "label": "Image dans l’image", "floating": True, "frame": frame(10, 62, 418, 235),
         "children": [{"type": "Other", "label": "Vidéo", "frame": frame(10, 62, 418, 235)},
                      # Its own full-screen view is not part of the video.
                      {"type": "Other", "label": "Contenu", "frame": frame(0, 0, 440, 956)}]},
    ],
}


def test_elements_under_a_floating_window_are_marked_covered():
    back, general, video = flatten(PIP_OVER_SETTINGS, 440, 956)
    assert back.covered_by == "Image dans l’image" and not back.floating
    assert general.covered_by == ""
    assert video.floating and video.covered_by == ""
    assert back.describe() == '[0] Button "Précédent" id=BackButton (covered by Image dans l’image) @(42,85)'


def text(label, x, y, w=100, h=20, confidence=1.0):
    return {"text": label, "confidence": confidence, "frame": frame(x, y, w, h)}


def test_screen_text_adds_only_what_the_tree_misses():
    elements = flatten(PIP_OVER_SETTINGS, 440, 956)
    texts = [
        text("Général ›", 0, 410, 200),          # the "Général" button already says it
        text("Plein écran", 300, 600),           # missing from the tree: added
        text("Annuler", 20, 500, confidence=0.1),  # too unsure
        text("27/27", 50, 100),                  # inside the floating video
        text("Ajouter", 20, 700),                # added, after "Plein écran" (top to bottom)
        text("Q Généra1", 0, 420, 200),          # misread (icon as Q, l as 1): still the same button
        # Letters of "Retour" are all in the button's label, but scattered: not the same text.
        text("Retour", 0, 430, 200),
    ]
    result = add_screen_text(elements, texts)
    added = [e for e in result if e.from_screen]
    assert [(e.index, e.label) for e in added] == [(3, "Retour"), (4, "Plein écran"), (5, "Ajouter")]
    assert added[1].describe() == '[4] Text "Plein écran" (read from screen) @(350,610)'


def test_screen_text_matches_abbreviations_inside_long_labels():
    page = {"type": "Application", "frame": frame(0, 0, 440, 956), "children": [
        {"type": "Other", "label": "À qui appartiennent vraiment vos VPN ? @Ced 295 \"J'aime\" 6,5 k vues il y a 5 heures",
         "frame": frame(0, 350, 440, 80)}]}
    elements = flatten(page, 440, 956)
    assert add_screen_text(elements, [text('@Ced 295 "J\'aime" 6,5 k vues il y a 5 h', 0, 400, 300)]) == elements


def test_elements_under_the_keyboard_are_covered_but_its_keys_are_not():
    form = {"type": "Application", "frame": frame(0, 0, 402, 874), "children": [
        {"type": "Window", "frame": frame(0, 0, 402, 874), "children": [
            {"type": "TextField", "label": "Nom", "frame": frame(16, 460, 370, 50)},
            {"type": "Button", "label": "ajouter un numéro", "frame": frame(16, 590, 370, 50)},
            {"type": "Keyboard", "frame": frame(0, 590, 402, 226), "children": [
                {"type": "Key", "label": "z", "frame": frame(44, 597, 40, 54)},
                {"type": "Key", "label": "Padding-Left", "frame": frame(0, 590, 0, 0)}]}]}]}
    name, button, key = flatten(form, 402, 874)
    assert (name.covered_by, button.covered_by, key.covered_by) == ("", KEYBOARD, "")
    assert key.floating and not button.floating
    assert button.describe() == '[1] Button "ajouter un numéro" (covered by the keyboard) @(201,615)'


def test_a_settings_switch_row_is_listed_as_the_switch_that_toggles():
    row = {"type": "Application", "frame": frame(0, 0, 402, 874), "children": [
        {"type": "Switch", "label": "Augmenter le contraste", "value": "0", "identifier": "TEXT_COLORS_DARKEN",
         "frame": frame(36, 610, 330, 28), "children": [
            {"type": "Button", "label": "Augmenter le contraste", "frame": frame(36, 610, 231, 28)},
            {"type": "Switch", "value": "0", "frame": frame(305, 610, 63, 28)}]}]}
    switches = [e for e in flatten(row, 402, 874) if e.type == "Switch"]
    assert [e.describe() for e in switches] == [
        '[1] Switch "Augmenter le contraste" value="0" id=TEXT_COLORS_DARKEN @(336,624)']
