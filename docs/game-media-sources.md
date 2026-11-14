# Game media sources

Downloaded on 2026-11-15 for the local OpenTournament interface. The images are
stored locally under `web/assets/games/`; the interface does not depend on remote
image requests. All six files preserve their downloaded bytes. Layout cropping
and sizing belong in CSS.

These assets and game trademarks belong to their respective owners. Their
availability on an official website is not an open-license grant, an endorsement,
or a transfer of rights.

| Local file | Media | Dimensions | Bytes | Owner | Direct source |
| --- | --- | --- | ---: | --- | --- |
| `cs2-cover.jpg` | JPEG, current Steam library hero artwork | 1920 × 620 | 247,991 | Valve Corporation | [Official Steam CDN](https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/730/library_hero.jpg) |
| `cs2-logo.png` | PNG, Counter-Strike website game icon | 512 × 512 | 8,204 | Valve Corporation | [Official Counter-Strike CDN](https://cdn.fastly.steamstatic.com/apps/csgo/images/csgo_react/global/cs2_icon_color_512x512.png) |
| `dota2-cover.jpg` | JPEG, official Dota 2 social artwork | 616 × 353 | 99,127 | Valve Corporation | [Official Dota 2 CDN](https://cdn.steamstatic.com/apps/dota2/images/dota2_social.jpg) |
| `dota2-logo.png` | PNG, transparent white Dota 2 symbol | 634 × 591 | 22,049 | Valve Corporation | [Official Dota 2 CDN](https://cdn.steamstatic.com/apps/dota2/images/dota_react/global/dota2_logo_symbol.png) |
| `valorant-cover.png` | PNG, Episode 8 Act I wallpaper preview | 854 × 484 | 614,598 | Riot Games, Inc. | [Official Riot media CDN](https://cmsassets.rgpub.io/sanity/images/dsfx7636/news/0c67438c8b3a418b5ca28f9f234506745493ae42-854x484.png?accountingTag=VAL) |
| `valorant-logo.svg` | SVG, red VALORANT symbol | 24 × 24 viewBox; scalable vector | 624 | Riot Games, Inc. | [Official Riot media CDN](https://cmsassets.rgpub.io/sanity/images/dsfx7636/content_organization/e5be4d2bb291c9f399ea1fde8ae2c69dc256733e-24x24.svg?accountingTag=VAL) |

Official discovery pages:

- [Counter-Strike 2](https://www.counter-strike.net/cs2) and [its Steam store page](https://store.steampowered.com/app/730/CounterStrike_2/).
- [Dota 2](https://www.dota2.com/home), including its stylesheet's logo reference and social preview metadata.
- [VALORANT media](https://playvalorant.com/en-us/media/), including the Episode 8 Act I Wallpapers thumbnail and product symbol asset.

The CS2 cover deliberately uses the Steam library hero instead of the older
official social preview that contains “Limited Test” text. Its characters sit on
the right side; a narrow card should crop toward the right. The Dota 2 logo is
white and needs a contrasting background. VALORANT's SVG contains no scripts,
external references, fonts, or embedded raster content.
