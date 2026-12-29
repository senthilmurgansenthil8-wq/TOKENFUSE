export type ThemePaletteId = 'neon-blue' | 'dual' | 'neon-rose';

export interface ThemePalette {
  id: ThemePaletteId;
  label: string;
  description: string;
  primary: string;
  secondary: string;
  soft: string;
  text: string;
  secondaryText: string;
  dark: string;
  chartSeries: [string, string, string, string, string];
  swatchClass: string;
  swatchStyle: string;
}

export const DEFAULT_THEME_ID: ThemePaletteId = 'dual';

export const THEME_PALETTES: Record<ThemePaletteId, ThemePalette> = {
  'neon-blue': {
    id: 'neon-blue',
    label: 'Neon Blue',
    description: 'Electric blue & deep cobalt accents on pure black',
    primary: '#00A3FE',
    secondary: '#007BFF',
    soft: '#5CC4FF',
    text: '#7DD3FC',
    secondaryText: '#60A5FA',
    dark: '#0066CC',
    chartSeries: ['#00A3FE', '#007BFF', '#38BDF8', '#22C55E', '#60A5FA'],
    swatchClass: '',
    swatchStyle: 'linear-gradient(135deg, #00A3FE 0%, #007BFF 100%)',
  },
  dual: {
    id: 'dual',
    label: 'Dual Blue/Rose',
    description: 'Balanced electric blue & neon rose cyber palette',
    primary: '#00A3FE',
    secondary: '#FF2E88',
    soft: '#5CC4FF',
    text: '#7DD3FC',
    secondaryText: '#FF7AB8',
    dark: '#0082D9',
    chartSeries: ['#00A3FE', '#FF2E88', '#38BDF8', '#FF6EB0', '#22C55E'],
    swatchClass: '',
    swatchStyle: 'linear-gradient(135deg, #00A3FE 0%, #FF2E88 100%)',
  },
  'neon-rose': {
    id: 'neon-rose',
    label: 'Neon Rose',
    description: 'Vivid neon rose & magenta accents on pure black',
    primary: '#FF2E88',
    secondary: '#FF5CA8',
    soft: '#FF70B3',
    text: '#FFA3CE',
    secondaryText: '#FFB3D6',
    dark: '#D61F69',
    chartSeries: ['#FF2E88', '#FF5CA8', '#FB7185', '#F472B6', '#F59E0B'],
    swatchClass: '',
    swatchStyle: 'linear-gradient(135deg, #FF2E88 0%, #FF5CA8 100%)',
  },
};

export const THEME_LIST: ThemePalette[] = [
  THEME_PALETTES['neon-blue'],
  THEME_PALETTES.dual,
  THEME_PALETTES['neon-rose'],
];

/**
 * Normalizes canonical and legacy stored theme identifiers from localStorage.
 */
export function normalizeThemeId(raw: unknown): ThemePaletteId {
  if (raw === 'neon-blue' || raw === 'purple') return 'neon-blue';
  if (raw === 'dual' || raw === 'cyan') return 'dual';
  if (raw === 'neon-rose' || raw === 'emerald' || raw === 'rose') return 'neon-rose';
  return DEFAULT_THEME_ID;
}

export function getThemePalette(id: unknown): ThemePalette {
  return THEME_PALETTES[normalizeThemeId(id)];
}

/**
 * Applies the selected theme immediately to <html> data attributes and CSS custom properties.
 */
export function applyThemeToDocument(id: unknown): ThemePalette {
  const palette = getThemePalette(id);
  const root = document.documentElement;
  root.setAttribute('data-theme', palette.id);
  root.setAttribute('data-accent', palette.id);
  root.style.setProperty('--tf-accent-primary', palette.primary);
  root.style.setProperty('--tf-accent-secondary', palette.secondary);
  root.style.setProperty('--tf-accent-soft', palette.soft);
  root.style.setProperty('--tf-accent-text', palette.text);
  root.style.setProperty('--tf-secondary-text', palette.secondaryText);
  root.style.setProperty('--tf-accent-dark', palette.dark);
  return palette;
}
