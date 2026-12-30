"""Semantic color palettes for the supported appearance preferences."""
from types import SimpleNamespace
from .preferences import COLOR_STYLES

FONT = 'Microsoft JhengHei'
_TOKENS = {
    'dark': dict(BG='#141B27', SURFACE='#1C2635', INK='#EAF0F8', MUTED='#A3B2C5',
        BORDER='#3B4B61', ACCENT='#53C8E8', ACCENT_HOVER='#87DDF2', TINT='#183C4D',
        SIDEBAR='#101722', SIDEBAR_HOVER='#26354A', STRIPE='#243145',
        ERROR='#F08086', SUCCESS='#72D6AA', DISABLED='#8897AB', BUTTON_INK='#10242A',
        WARNING='#F2BC62', RUNNING='#7DA9FF', TEAM='#B29BFF'),
    'light': dict(BG='#F2F5FA', SURFACE='#FFFFFF', INK='#202D42', MUTED='#52647B',
        BORDER='#CED8E6', ACCENT='#086D87', ACCENT_HOVER='#07586D', TINT='#DEF2F8',
        SIDEBAR='#E8EEF7', SIDEBAR_HOVER='#DCE7F4', STRIPE='#EFF4FA',
        ERROR='#AE3542', SUCCESS='#1C7050', DISABLED='#6A7A90', BUTTON_INK='#FFFFFF',
        WARNING='#865300', RUNNING='#305BB6', TEAM='#7150B5'),
}
_STYLE_TOKENS = {
    'violet': {
        'dark': dict(ACCENT='#B29BFF', ACCENT_HOVER='#C9B8FF', TINT='#302943', BUTTON_INK='#201331'),
        'light': dict(ACCENT='#6946B6', ACCENT_HOVER='#553591', TINT='#F0EAFF', BUTTON_INK='#FFFFFF'),
    },
    'forest': {
        'dark': dict(ACCENT='#69CBB5', ACCENT_HOVER='#94DECA', TINT='#173A32', BUTTON_INK='#082C26'),
        'light': dict(ACCENT='#136F60', ACCENT_HOVER='#0D594D', TINT='#E0F3EC', BUTTON_INK='#FFFFFF'),
    },
}


def palette(name, color_style='ocean'):
    if name not in _TOKENS: raise ValueError('不支援的外觀主題。')
    if color_style not in COLOR_STYLES: raise ValueError('不支援的配色風格。')
    colors = dict(_TOKENS[name])
    # Informational notices retain their meaning when the action accent changes.
    colors.update(INFO=colors['ACCENT'], TINT_INFO=colors['TINT'])
    colors.update(_STYLE_TOKENS.get(color_style, {}).get(name, {}))
    return SimpleNamespace(**colors, FONT=FONT)
