import type { TextKey } from './i18n'
import { contrastOverrides, contrastTokens } from './contrast'
import {
  appearanceCacheKey,
  defaultMotionPreference,
  normalizeMotion,
  setMotionPreference,
  type MotionPreference,
} from './motion'

/** Visual style: an independent token set layered under the light/dark theme. */
export type StyleId = 'mineral' | 'ink' | 'graphite'
export type FontId = 'system' | 'harmony' | 'misans' | 'notoSans' | 'notoSerif' | 'wenkai'
export type ChatFontId = 'inherit' | FontId

export interface ComposerGlass {
  enabled: boolean
  /** Percent; 0 is opaque and higher values make the composer more translucent. */
  transparency: number
  /** Pixels; backdrop blur radius behind the floating composer. */
  blur: number
  /** Percent; strength of specular highlights, inner glass bevel, and depth shadow. */
  lighting: number
}

export interface Appearance {
  style: StyleId
  uiFont: FontId
  chatFont: ChatFontId
  motion: MotionPreference
  showPet: boolean
  /** Percent; scales neutral token contrast against their surface. */
  contrast: number
  /** Percent; whole-window zoom like a browser's Ctrl +/-. */
  zoom: number
  /** Frosted glass and optical light/shadow surface for the Agentic composer. */
  composerGlass: ComposerGlass
}

export const contrastRange = { min: 80, max: 200, step: 5 } as const
/** Browser-like zoom stops; keyboard and slider both move between them. */
export const zoomSteps = [67, 75, 80, 90, 100, 110, 125, 150, 175, 200] as const

export const composerGlassRanges = {
  transparency: { min: 0, max: 85, step: 5 },
  blur: { min: 0, max: 40, step: 2 },
  lighting: { min: 0, max: 100, step: 5 },
} as const

export const defaultComposerGlass: ComposerGlass = {
  enabled: true,
  transparency: 30,
  blur: 8,
  lighting: 65,
}

export const defaultAppearance: Appearance = {
  style: 'mineral',
  uiFont: 'system',
  chatFont: 'inherit',
  motion: defaultMotionPreference,
  showPet: true,
  contrast: 120,
  zoom: 100,
  composerGlass: { ...defaultComposerGlass },
}

function clampStepped(
  value: unknown,
  fallback: number,
  range: { readonly min: number; readonly max: number; readonly step: number },
) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback
  return Math.min(range.max, Math.max(range.min, Math.round(value / range.step) * range.step))
}

function normalizeContrast(value: unknown) {
  return clampStepped(value, defaultAppearance.contrast, contrastRange)
}

export function normalizeComposerGlass(value: unknown): ComposerGlass {
  const source = (value && typeof value === 'object' ? value : {}) as Partial<ComposerGlass>
  return {
    enabled:
      typeof source.enabled === 'boolean' ? source.enabled : defaultComposerGlass.enabled,
    transparency: clampStepped(
      source.transparency,
      defaultComposerGlass.transparency,
      composerGlassRanges.transparency,
    ),
    blur: clampStepped(source.blur, defaultComposerGlass.blur, composerGlassRanges.blur),
    lighting: clampStepped(
      source.lighting,
      defaultComposerGlass.lighting,
      composerGlassRanges.lighting,
    ),
  }
}

export function composerGlassVars(glass: ComposerGlass) {
  const normalized = normalizeComposerGlass(glass)
  const fill = 100 - normalized.transparency
  const light = normalized.lighting / 100
  const saturate =
    normalized.blur > 0
      ? Math.round(115 + (normalized.blur / composerGlassRanges.blur.max) * 55 + light * 20)
      : 100
  return {
    '--yz-composer-fill': `${fill}%`,
    '--yz-composer-popover-fill': `${Math.max(fill, 82)}%`,
    '--yz-composer-blur': `${normalized.blur}px`,
    '--yz-composer-saturate': `${saturate}%`,
    '--yz-composer-light': light.toFixed(2),
    '--yz-composer-accent-sheen': `${(light * 4.5).toFixed(2)}%`,
    '--yz-composer-accent-shadow': `${(light * 10).toFixed(2)}%`,
  } as const
}

export function applyComposerGlass(glass: ComposerGlass) {
  const normalized = normalizeComposerGlass(glass)
  const root = document.documentElement
  root.dataset.composerGlass = normalized.enabled ? 'on' : 'off'
  for (const [token, value] of Object.entries(composerGlassVars(normalized))) {
    root.style.setProperty(token, value)
  }
}

function normalizeZoom(value: unknown) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return defaultAppearance.zoom
  return zoomSteps.reduce((best, item) =>
    Math.abs(item - value) < Math.abs(best - value) ? item : best,
  )
}

/** Next zoom stop in the given direction; 0 resets. */
export function stepZoom(current: number, direction: -1 | 0 | 1): number {
  if (direction === 0) return defaultAppearance.zoom
  const index = zoomSteps.indexOf(normalizeZoom(current) as (typeof zoomSteps)[number])
  return zoomSteps[Math.min(zoomSteps.length - 1, Math.max(0, index + direction))]
}

/** Ctrl/CMD with + = - 0 (main row or numpad), regardless of Shift and keyboard layout. */
export function zoomShortcut(event: KeyboardEvent, mac: boolean): -1 | 0 | 1 | undefined {
  if (event.isComposing || event.altKey) return
  if (!(mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey)) return
  if (['=', '+'].includes(event.key) || ['Equal', 'NumpadAdd'].includes(event.code)) return 1
  if (['-', '_'].includes(event.key) || ['Minus', 'NumpadSubtract'].includes(event.code)) return -1
  if (event.key === '0' || ['Digit0', 'Numpad0'].includes(event.code)) return 0
}

export const styles: { id: StyleId; label: TextKey; swatches: string[] }[] = [
  { id: 'mineral', label: 'styleMineral', swatches: ['#eceef1', '#ffffff', '#0f5c4a', '#a0620b'] },
  { id: 'ink', label: 'styleInk', swatches: ['#15302a', '#fafbfa', '#1c7356', '#b07415'] },
  {
    id: 'graphite',
    label: 'styleGraphite',
    swatches: ['#efefee', '#ffffff', '#1f262c', '#4f9a3e'],
  },
]

const systemSans =
  "'Segoe UI Variable Text', 'Segoe UI', 'Microsoft YaHei UI', 'Microsoft YaHei', sans-serif"
const systemSerif = "'Source Han Serif SC', 'Noto Serif CJK SC', SimSun, serif"

interface FontEntry {
  id: FontId
  label: TextKey
  kind: 'sans' | 'serif' | 'script'
  family: string
  /** Lazily injects the bundled @font-face rules; glyph chunks then load on demand by unicode-range. */
  load?: () => Promise<unknown>
  /** Only offered for conversation text. */
  chatOnly?: boolean
}

export const fonts: FontEntry[] = [
  { id: 'system', label: 'fontSystem', kind: 'sans', family: systemSans },
  {
    id: 'harmony',
    label: 'fontHarmony',
    kind: 'sans',
    family: `'HarmonyOS Sans SC', ${systemSans}`,
    load: () =>
      Promise.all([
        import('../../node_modules/harmonyos-sans-sc-webfont-splitted/dist/Regular.css'),
        import('../../node_modules/harmonyos-sans-sc-webfont-splitted/dist/Medium.css'),
        import('../../node_modules/harmonyos-sans-sc-webfont-splitted/dist/Semibold.css'),
      ]),
  },
  {
    id: 'misans',
    label: 'fontMiSans',
    kind: 'sans',
    family: `'MiSans VF', ${systemSans}`,
    load: () => import('misans/lib/Normal/MiSansVF.min.css'),
  },
  {
    id: 'notoSans',
    label: 'fontNotoSans',
    kind: 'sans',
    family: `'Noto Sans SC Variable', ${systemSans}`,
    load: () => import('@fontsource-variable/noto-sans-sc/index.css'),
  },
  {
    id: 'notoSerif',
    label: 'fontNotoSerif',
    kind: 'serif',
    family: `'Noto Serif SC Variable', ${systemSerif}`,
    load: () => import('@fontsource-variable/noto-serif-sc/index.css'),
  },
  {
    id: 'wenkai',
    label: 'fontWenKai',
    kind: 'script',
    family: `'LXGW WenKai Screen', ${systemSans}`,
    load: () => import('lxgw-wenkai-screen-webfont/lxgwwenkaigbscreen.css'),
    chatOnly: true,
  },
]

const loaded = new Map<FontId, Promise<unknown>>()
function ensureFont(id: FontId) {
  const entry = fonts.find((font) => font.id === id)
  if (!entry?.load) return Promise.resolve()
  if (!loaded.has(id))
    loaded.set(
      id,
      entry.load().catch(() => loaded.delete(id)),
    )
  return loaded.get(id)!
}

/** Settings previews render every face in its own font. */
export function preloadFonts() {
  return Promise.all(fonts.map((font) => ensureFont(font.id)))
}

export function normalizeAppearance(value: unknown): Appearance {
  const source = (value && typeof value === 'object' ? value : {}) as Partial<Appearance>
  const style = styles.some((item) => item.id === source.style)
    ? source.style!
    : defaultAppearance.style
  const uiFont = fonts.some((item) => item.id === source.uiFont && !item.chatOnly)
    ? source.uiFont!
    : defaultAppearance.uiFont
  const chatFont =
    source.chatFont === 'inherit' || fonts.some((item) => item.id === source.chatFont)
      ? source.chatFont!
      : defaultAppearance.chatFont
  return {
    style,
    uiFont,
    chatFont,
    motion: normalizeMotion(source.motion),
    showPet: typeof source.showPet === 'boolean' ? source.showPet : defaultAppearance.showPet,
    contrast: normalizeContrast(source.contrast),
    zoom: normalizeZoom(source.zoom),
    composerGlass: normalizeComposerGlass(source.composerGlass),
  }
}

/** Re-derives contrast overrides from the base tokens of the active style and theme. */
export function applyContrast(percent: number) {
  const root = document.documentElement
  for (const token of contrastTokens) root.style.removeProperty(token)
  const computed = getComputedStyle(root)
  const overrides = contrastOverrides((token) => computed.getPropertyValue(token).trim(), percent)
  for (const [token, value] of Object.entries(overrides)) root.style.setProperty(token, value)
}

export function cachedAppearance(): Appearance {
  try {
    return normalizeAppearance(JSON.parse(localStorage.getItem(appearanceCacheKey) || 'null'))
  } catch {
    return defaultAppearance
  }
}

/** Applies style, fonts, contrast and zoom to the document root; the caller syncs native chrome afterwards. */
export async function applyAppearance(appearance: Appearance) {
  setMotionPreference(appearance.motion)
  const root = document.documentElement
  root.dataset.style = appearance.style
  const ui = fonts.find((font) => font.id === appearance.uiFont) ?? fonts[0]
  const chat =
    appearance.chatFont === 'inherit'
      ? ui
      : (fonts.find((font) => font.id === appearance.chatFont) ?? ui)
  root.style.setProperty('--yz-font', ui.family)
  root.style.setProperty('--yz-font-chat', chat.family)
  root.dataset.uiFont = ui.kind
  root.dataset.chatFont = chat.kind
  applyContrast(appearance.contrast)
  applyComposerGlass(appearance.composerGlass)
  root.style.setProperty('--yz-zoom', String(appearance.zoom / 100))
  void window.yzpt?.app.zoom?.(appearance.zoom / 100)
  try {
    localStorage.setItem(appearanceCacheKey, JSON.stringify(appearance))
  } catch {
    /* per-viewer cache only */
  }
  await Promise.all([ensureFont(ui.id), ensureFont(chat.id)])
}

/** Reads the resolved chrome tokens so the native title bar overlay matches the active style. */
export function chromeColors() {
  const style = getComputedStyle(document.documentElement)
  const read = (name: string, fallback: string) => {
    const value = style.getPropertyValue(name).trim()
    return /^#[0-9a-f]{6}$/i.test(value) ? value : fallback
  }
  return {
    overlay: read('--yz-titlebar', '#eceef1'),
    symbol: read('--yz-titlebar-text', '#18212b'),
    background: read('--yz-bg', '#f1f3f5'),
  }
}
