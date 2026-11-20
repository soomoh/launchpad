# Web performance — fast by construction

Read before building or reviewing a public page or site. A page feels fast when
the first screen paints from cached HTML with nothing blocking it, and
everything else arrives without moving what is already there. These defaults
cost no framework; each exception gets a reason in the plan.

## Budget

Set a weight budget in the plan for each page type and enforce it in the
browser suite (see `${CLAUDE_PLUGIN_ROOT}/skills/engineering/references/browser-testing.md`).
Starting points for a content page, compressed: HTML under 50 KB, CSS under
30 KB, JS under 20 KB, fonts under 120 KB, the largest image under 150 KB.
Raise one only with the reason written beside it.

## The first screen

- **HTML first.** Static or server-rendered pages. JavaScript ships only for
  a part that is truly interactive, as an island, loaded when it becomes
  visible or the browser is idle.
- **Inline small CSS.** A stylesheet of a few KB costs less inlined than as a
  blocking request.
- **The main image is known in advance.** Preload it with
  `fetchpriority="high"`, serve AVIF or WebP with a fallback through
  `<picture>`, and give it `width` and `height`. Use `media` on the preload
  when the image differs by viewport or reduced-motion preference.
- **Fonts don't move the page.** Self-host one or two WOFF2 files, subset to
  the scripts the site uses, preload only the faces above the fold, set
  `font-display: swap`, and give the fallback matched metrics (`size-adjust`,
  `ascent-override`) so the swap doesn't shift layout.

## Everything below the fold

- Images get `loading="lazy"`, `decoding="async"`, explicit dimensions, and
  `srcset`/`sizes`.
- Long sections and embeds get `content-visibility: auto` with a
  `contain-intrinsic-size`, so the browser skips them until they near view.
- Use an `IntersectionObserver` for reveal and header state, never a scroll
  listener.

## One bold piece, cheaply

A heavy visual (canvas, WebGL, video, a large animation) is a still image
first. Load its code with a dynamic `import()` in `requestIdleCallback` (a
`setTimeout` fallback where it's missing, as in Safari), cap
its device-pixel ratio, pause it when off-screen or the tab is hidden
(`visibilitychange`), and give reduced motion a designed still version.
One such piece per page. Embeds and demos below the fold load on approach,
never eagerly.

## Delivery

- Hashed asset filenames served with `Cache-Control: public,
  max-age=31536000, immutable`; HTML revalidates (`no-cache`), never
  `no-store`.
- Page-to-page motion uses cross-document view transitions
  (`@view-transition { navigation: auto; }`) where supported, as progressive
  enhancement.
- Third-party scripts, trackers and session replay are a weight and privacy
  cost. Each needs the user's explicit decision.
