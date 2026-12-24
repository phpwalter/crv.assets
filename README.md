# crv.assets

Original, full-size artwork for the **Classic Radio Vault**. These files are never served directly: `crv.gen` reads them and publishes resized WebP copies.

The full architecture is in [crv.gen/docs/ARCHITECTURE.md](https://github.com/phpwalter/crv.gen/blob/main/docs/ARCHITECTURE.md).

## Layout

```
site/                                   logo, medallion (square logo), hero image, textures
favicon_io/                             browser and phone icons (copied to the site root as they are)
genre/<genre-slug>/<genre-slug>-card.png
                    <genre-slug>-banner.png   (genre page heading)
shows/<genre-slug>/<show-slug>/<show-slug>-card.png
                              <show-slug>-card-mobile.png   (optional: wide version for narrow screens)
                              <show-slug>-card-vertical.png (optional: 3:4 vertical card, for future use)
                              <show-slug>-hero.png          (optional)
people/<last-first>/                    portraits
```

## Rules

- **PNG only.** Originals are lossless, and the generator makes the WebP versions.
- **Names:** lowercase ASCII with hyphens. `<slug>-<kind>.png`, where kind is `card`, `hero` and so on. A second variant adds `-2`.
- **Slugs match the site URLs:** `genre/science-fiction/` → `/genre/science-fiction/`, `shows/mystery/the-shadow/` → `/shows/the-shadow/`.
- Show folders are grouped by genre. Moving a show to another genre folder never changes its URL.
- Card art contains the title lettering. Text equivalents come from the database. See "Title art" in the architecture doc.

## Card sizes

| Kind | Original size |
|------|---------------|
| Genre card | 2000 × 500 (4:1) |
| Show card | about 1400 × 1120 (5:4) |
| Show card, mobile | about 2114 × 744 (2.84:1) |
| Show card, vertical | about 864 × 1152 (3:4) |
| Genre page banner | 2000 × 300 |

## Adding a show

From `crv.gen`: `npm run new-show -- mystery "The Shadow"` creates `shows/mystery/the-shadow/`. Drop in `the-shadow-card.png`, then commit here.
