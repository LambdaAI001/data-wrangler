# Bella design system

shadcn/ui (Radix base, `radix-nova` style, lucide icons) plus Vercel AI Elements, themed for
Britam. Components are copied into the repo; edit them freely, they are ours.

## Rule: Tailwind only

Style everything with Tailwind utility classes. No hand-written CSS rules or selectors.
`src/styles.css` holds only Tailwind directives (`@import`, `@plugin`, `@source`,
`@custom-variant`, `@theme`), the theme tokens below, and shadcn's generated `@layer base`
block. Join classes with `cn()` from `@/lib/utils` (clsx + tailwind-merge).

## What is installed

- `src/components/ui/`: alert-dialog, avatar, badge, button, button-group, card, checkbox,
  collapsible, command (cmdk), dialog, dropdown-menu, hover-card, input, input-group, label,
  popover, progress, resizable (react-resizable-panels), scroll-area, select, separator,
  sheet, sidebar, skeleton, sonner, spinner, table, tabs, textarea, toggle, toggle-group,
  tooltip. `use-mobile` (used by sidebar) is in `src/lib/hooks/`.
- `src/components/ai-elements/`: artifact, chain-of-thought, code-block (shiki), conversation
  (use-stick-to-bottom), image, message (also provides `MessageResponse`, `MessageActions`;
  the old `response` and `actions` components were merged into it), plan, prompt-input,
  reasoning, shimmer (replaces the old `loader`), suggestion, task, tool. They import types
  from the `ai` package only (a dev dependency); we do not use the AI SDK runtime, our
  backend has its own SSE protocol.
- Already mounted in `src/main.tsx`: `ThemeProvider`, `TooltipProvider`, `<Toaster />`
  (call `toast()` from `sonner`).

## Helpers in `src/lib/`

- `utils.ts`: `cn()`.
- `theme.tsx`: `ThemeProvider`, `useTheme()` (`light` / `dark` / `system`, stored in
  localStorage, applied as the `.dark` class on `<html>`).
- `markdown.ts`: `safeStreamdownProps`. `MessageResponse` and `ReasoningContent` spread it
  last, so raw HTML stays disabled, images are blocked and links are limited to http(s) and
  mailto. Any new Streamdown usage must spread it last too.
- `vega.ts`: `isVegaLiteContentType()`, `blockingVegaLoader`, `safeEmbedOptions(theme)` for
  vega-embed (no network loads, `ast: true` with vega-interpreter, no action menu).
- `assets.ts`: `bellaHuman` (sign-in and welcome only) and `bellaRobot` (in-app avatar,
  thinking indicator, empty states) as AVIF/WebP srcsets for `<picture>`. Regenerate with
  `npm run optimize-assets`; never import the original PNGs.

## Theme tokens

Defined in `src/styles.css` as OKLCH CSS variables on `:root` and `.dark`, exposed as
Tailwind colours (`bg-primary`, `text-muted-foreground`, `border-border`, ...).

| Token | Use |
|---|---|
| `background`, `foreground` | Page. Cool off-white / deep navy ink (dark: navy-black / near-white). |
| `card`, `popover` (+ `-foreground`) | Raised surfaces. |
| `primary` (+ `-foreground`) | Britam blue `#0049AD`, sampled from the artwork. Lighter blue with dark text in dark mode. |
| `brand`, `brand-foreground` | Same blue as an explicit brand colour (logos, hero accents). |
| `brand-red` | Britam red `#E61E22`. Use sparingly: a dot, a small marker, never large fills. |
| `secondary`, `muted`, `accent` (+ `-foreground`) | Quiet fills; `accent` is the hover/selected fill shadcn uses. |
| `destructive` (+ `-foreground`) | Errors and delete actions (a deeper red than `brand-red`). |
| `border`, `input`, `ring` | Lines, field borders, focus rings. |
| `chart-1` .. `chart-5` | Categorical chart colours: blue, cyan, amber, teal, red. |
| `sidebar-*` | Sidebar surface, text, active item, border, ring. |
| `radius` | Base corner radius (0.625rem); `rounded-sm` .. `rounded-4xl` scale from it. |

Fonts: Inter Variable with optical sizing (`font-sans`, also `font-heading`; a free lookalike of Perplexity's FK Grotesk Neue) and Geist Mono Variable
(`font-mono`), self-hosted via `@fontsource-variable`.

Every text/background token pair meets WCAG AA (4.5:1) in both modes, and every chart colour
reaches at least 3:1 against the background.

## Adding components

From `web/`:

```sh
npx shadcn@4.23.1 add <name>                 # shadcn/ui, lands in src/components/ui
npx shadcn@4.23.1 add @ai-elements/<name>    # AI Elements, lands in src/components/ai-elements
```

Answer "no" when asked to overwrite existing files, unless you mean to. After adding:
replace any `from "cn"` import with `from "@/lib/utils"`, pin new dependencies to exact
versions in `package.json`, and run `npm run typecheck`, `npm test` and `npm run build`.
