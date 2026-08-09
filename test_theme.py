"""Guards the dark theme against the way it is most likely to break.

Nothing here renders a page or checks a colour by eye. These tests protect
one invariant: the ROLES block in :root and the [data-theme="dark"] block
must define the same set of token names.

That invariant matters because of how the two blocks fail when they drift.
Adding a role to :root and forgetting its dark counterpart does not raise
anything — the light value is simply inherited, so one element keeps a
white background on a dark page. Removing a role from :root and leaving it
in the dark block is worse: it looks tidy and does nothing at all. Neither
shows up on the light theme a developer usually has open.
"""

import re
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CSS_PATH = BASE_DIR / 'static' / 'css' / 'style.css'
BASE_TEMPLATE = BASE_DIR / 'templates' / 'base.html'

# The :root block. Scoped to this first because the banner comment at the top
# of the file lists the three layers by name — searching the whole file for
# "2. ROLES" matches that contents list, whose span holds no tokens at all.
ROOT_BLOCK = re.compile(r':root\s*\{(?P<body>[^}]*)\}', re.DOTALL)

# The ROLES section within :root, delimited by the banner comments around it.
ROLES_SECTION = re.compile(r'2\.\s*ROLES(?P<body>.*?)3\.\s*ALIASES', re.DOTALL)

# The first [data-theme="dark"] block. The Bootstrap bridge further down the
# file reuses the selector, so this stops at the first closing brace.
DARK_BLOCK = re.compile(r'\[data-theme="dark"\]\s*\{(?P<body>[^}]*)\}', re.DOTALL)

TOKEN_DEF = re.compile(r'(--[a-z0-9-]+)\s*:', re.IGNORECASE)


def _tokens(text):
    """Custom-property names defined in a chunk of CSS.

    Bootstrap's own variables are excluded: the bridge block sets --bs-*
    names to translate our tokens into Bootstrap's, which is a different
    job from defining a role and would otherwise fail the parity check.
    """
    return {
        name for name in TOKEN_DEF.findall(text)
        if not name.startswith('--bs-')
    }


class TokenParityTests(unittest.TestCase):
    """The two token sets must match, in both directions."""

    @classmethod
    def setUpClass(cls):
        cls.css = CSS_PATH.read_text(encoding='utf-8')

        root = ROOT_BLOCK.search(cls.css)
        assert root, 'Could not find the :root block in style.css'

        roles = ROLES_SECTION.search(root.group('body'))
        dark = DARK_BLOCK.search(cls.css)

        # Asserting here rather than letting the searches return None and
        # fail every test below with an unhelpful AttributeError.
        assert roles, 'Could not find the ROLES section of :root in style.css'
        assert dark, 'Could not find a [data-theme="dark"] block in style.css'

        cls.light_roles = _tokens(roles.group('body'))
        cls.dark_roles = _tokens(dark.group('body'))

    def test_found_a_plausible_number_of_roles(self):
        """Catches the parser silently matching almost nothing.

        Without this, a banner comment reworded to drop the words "2. ROLES"
        would make both sets empty, and empty sets compare equal — the two
        tests below would pass while checking nothing at all.
        """
        self.assertGreater(
            len(self.light_roles), 20,
            'Found only {} role tokens, so the section markers in style.css '
            'have probably changed and this file is no longer parsing '
            'them.'.format(len(self.light_roles)),
        )

    def test_every_light_role_has_a_dark_value(self):
        missing = sorted(self.light_roles - self.dark_roles)
        self.assertEqual(
            missing, [],
            'These roles are defined in :root but not in [data-theme="dark"], '
            'so they keep their light value on a dark page: '
            '{}'.format(', '.join(missing)),
        )

    def test_no_dark_value_without_a_role(self):
        orphaned = sorted(self.dark_roles - self.light_roles)
        self.assertEqual(
            orphaned, [],
            'These are set in [data-theme="dark"] but are not roles in :root, '
            'so nothing reads them: {}'.format(', '.join(orphaned)),
        )


def _relative_luminance(hex_colour):
    """WCAG 2.1 relative luminance."""
    h = hex_colour.lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    channels = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    """WCAG 2.1 contrast ratio, 1.0 to 21.0."""
    a, b = _relative_luminance(fg), _relative_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


class DarkContrastTests(unittest.TestCase):
    """Dark text tokens must stay legible on dark surfaces.

    Picking dark values by eye is unreliable in a way picking light ones is
    not: a foreground can look fine on a near-black background at full
    brightness and disappear on a dimmed laptop screen. These pairings are
    the ones the templates actually produce.

    Only the dark theme is asserted. The light palette predates this work
    and has one token below AA (--text-tertiary at 2.54:1 on white), so
    covering both directions here would fail on arrival.
    """

    # (foreground token, background token). AA needs 4.5:1 for normal text.
    PAIRINGS = [
        ('--text-primary', '--surface-raised'),
        ('--text-primary', '--surface-sunken'),
        ('--text-body', '--surface-raised'),
        ('--text-body', '--surface-page'),
        ('--text-body', '--surface-hover'),
        ('--text-body', '--surface-overlay'),
        ('--text-secondary', '--surface-raised'),
        ('--text-secondary', '--surface-page'),
        ('--text-tertiary', '--surface-raised'),
        ('--text-tertiary', '--surface-page'),
        ('--text-tertiary', '--surface-sunken'),
        # The weakest text on the lightest surface — the tightest pairing
        # the palette produces, and the one that constrains --text-tertiary.
        ('--text-tertiary', '--surface-hover'),
        ('--text-secondary', '--surface-hover'),
        ('--text-secondary', '--surface-sunken'),
        ('--text-secondary', '--surface-overlay'),
        ('--brand-accent', '--surface-raised'),
        ('--amount-positive', '--surface-raised'),
        ('--amount-negative', '--surface-raised'),
        ('--tint-success-fg', '--tint-success-bg'),
        ('--tint-danger-fg', '--tint-danger-bg'),
        ('--tint-warning-fg', '--tint-warning-bg'),
        ('--tint-info-fg', '--tint-info-bg'),
        ('--tint-purple-fg', '--tint-purple-bg'),
    ]

    MINIMUM = 4.5

    @classmethod
    def setUpClass(cls):
        css = CSS_PATH.read_text(encoding='utf-8')
        dark = DARK_BLOCK.search(css)
        assert dark, 'Could not find a [data-theme="dark"] block in style.css'
        cls.values = dict(
            re.findall(r'(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\s*;', dark.group('body'))
        )

    def test_text_meets_aa_on_its_surfaces(self):
        failures = []
        for fg, bg in self.PAIRINGS:
            # A pairing naming a token that no longer exists is a failure in
            # itself — silently skipping it would hide the removal.
            self.assertIn(fg, self.values, '{} is not a hex value in the dark block'.format(fg))
            self.assertIn(bg, self.values, '{} is not a hex value in the dark block'.format(bg))

            ratio = _contrast(self.values[fg], self.values[bg])
            if ratio < self.MINIMUM:
                failures.append('{} on {} is {:.2f}:1'.format(fg, bg, ratio))

        self.assertEqual(
            failures, [],
            'Below WCAG AA ({}:1) in the dark theme: {}'.format(
                self.MINIMUM, '; '.join(failures)),
        )


class NoFlashTests(unittest.TestCase):
    """The theme must be resolved before the first paint.

    Ordering is the whole point of the inline script, and it is exactly the
    kind of thing a later tidy-up moves without noticing: the page still
    works in light mode, and the regression is a white flash that only a
    dark-mode user on a cold cache ever sees.
    """

    @classmethod
    def setUpClass(cls):
        cls.html = BASE_TEMPLATE.read_text(encoding='utf-8')

    def test_theme_script_runs_before_the_stylesheet_loads(self):
        script = self.html.index("localStorage.getItem('theme')")
        stylesheet = self.html.index("css/style.css")
        self.assertLess(
            script, stylesheet,
            'The theme script must come before the stylesheet link, or the '
            'browser paints the light theme while the CSS is still loading.',
        )

    def test_theme_script_is_inline(self):
        """An external file would be a request, and a request is a flash."""
        head = self.html[:self.html.index('</head>')]
        script_tag = head[head.index('<script'):head.index('</script>')]
        self.assertNotIn(
            'src=', script_tag,
            'The theme script must stay inline. Loading it from a file '
            'reintroduces the flash it exists to prevent.',
        )

    def test_html_element_carries_a_default_theme(self):
        """So a browser with JavaScript disabled still gets a coherent page."""
        self.assertRegex(self.html, r'<html[^>]*data-theme="light"')

    def test_toggle_is_not_inside_any_conditional(self):
        """Login and register extend base.html.

        A toggle rendered only for signed-in users cannot be reached from
        the two pages a new visitor actually sees first — and the toggle
        sitting *before* some later {% if %} proves nothing, so this counts
        tag depth at the toggle's position instead.
        """
        before = self.html[:self.html.index('id="themeToggle"')]
        depth = len(re.findall(r'\{%\s*if\b', before)) - len(re.findall(r'\{%\s*endif\s*%\}', before))
        self.assertEqual(
            depth, 0,
            'The theme toggle is nested {} template conditional(s) deep. It '
            'must render for anonymous visitors too, since login and '
            'register extend this template.'.format(depth),
        )
